import { useEffect, useRef, useState } from "react";
import { Link } from "react-router-dom";
import { api, backendOrigin } from "../api";
import IngredientProvenance from "../components/IngredientProvenance";
import RecipeForm from "../components/RecipeForm";
import RecipeFacetFilter from "../components/RecipeFacetFilter";
import InfoTip from "../components/InfoTip";
import RestrictionWarnings from "../components/RestrictionWarnings";
import { useBackgroundJob } from "../hooks/useBackgroundJob";
import { applyFacets, derivedTagBases, derivedTagLabel, emptySelection } from "../utils/recipeFacets";

// Per-row shorthand for IngredientProvenance's full banner. A bulk review
// has forty rows and no space for a paragraph each, but "which of these
// were actually checked" is the question the screen exists to answer --
// so the wording still never says "verified" about anything that was not.
const PROVENANCE_TAG = {
  two_pass: { label: "verified", className: "tag-verified" },
  jsonld: { label: "publisher data", className: "" },
  single_call: { label: "unchecked", className: "tag-warning" },
};

export default function RecipesPage() {
  const [recipes, setRecipes] = useState([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState(null);
  const [showAddForm, setShowAddForm] = useState(false);
  const [stapleOnly, setStapleOnly] = useState(false);
  const [search, setSearch] = useState("");
  // Sorting is the server's job (B24.8). Doing it in the browser would
  // mean sorting whatever subset the server happened to return, which is
  // the same class of quiet wrongness the catalog truncation was.
  const [sort, setSort] = useState("title");
  // Facet selection lives here rather than in the query string: derived
  // tags are recomputed per read and never stored, so the server cannot
  // filter on them at all. The server still narrows by title/staple; the
  // facets narrow what came back. See utils/recipeFacets.js.
  const [facets, setFacets] = useState(emptySelection());
  // Bulk selection. Ids rather than indices, because the visible list is
  // re-derived from the facets on every render and an index means a
  // different recipe the moment a filter changes.
  const [selectedIds, setSelectedIds] = useState(() => new Set());
  const [deleting, setDeleting] = useState(false);

  // POST /recipes/import enqueues a background job (see recipes.py's
  // import_recipe) rather than blocking for the full
  // URL-fetch/PDF-extract/Ollama duration.
  // importJob.busy/.status drive the button/label states below;
  // enqueueError covers the synchronous "you didn't provide anything"
  // 400 that the endpoint still raises before ever creating a job, which
  // importJob itself has no way to see.
  const importJob = useBackgroundJob("chef.job.recipe_import");
  const [enqueueError, setEnqueueError] = useState(null);
  const [importPreview, setImportPreview] = useState(null); // RecipeCreate-shaped
  // Backlog B3.1 -- RecipeImportResponse carries these alongside the
  // parsed recipe, computed against current household restrictions at
  // import time so a conflict is visible before the recipe is ever saved.
  const [importWarnings, setImportWarnings] = useState(null);
  // Whether the ingredients in the preview were checked against a source
  // or only produced by a model -- stated on the review screen rather
  // than only in the container log. See IngredientProvenance.jsx.
  const [importProvenance, setImportProvenance] = useState(null);
  // Times/temperatures a step states that the source never did (see
  // recipe_service.unverified_instruction_facts). Instructions are the
  // one list nothing used to check at all.
  const [importInstructionWarnings, setImportInstructionWarnings] = useState([]);
  const [importText, setImportText] = useState("");
  const [importUrl, setImportUrl] = useState("");

  useEffect(() => {
    if (!importJob.result) return;
    setImportPreview(importJob.result.recipe);
    setImportWarnings({
      matches: importJob.result.restriction_warnings,
      crossContactMatches: importJob.result.cross_contact_warnings,
      selfDeclaredFreeMatches: importJob.result.self_declared_free_warnings,
    });
    setImportProvenance(importJob.result.ingredient_provenance || null);
    setImportInstructionWarnings(importJob.result.instruction_warnings || []);
    importJob.clear();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [importJob.result]);

  // Batch import from a folder mounted into the container (see
  // Settings > Integrations > "Recipe import folder path", and the WIKI
  // for the compose volume mount). One scan can mean dozens of
  // sequential Ollama calls, so it reuses the same background-job plus
  // review-then-confirm shape as every other AI batch import -- nothing
  // lands in the recipes table until the household confirms.
  const [showFolderImport, setShowFolderImport] = useState(false);
  const folderScanJob = useBackgroundJob("chef.job.recipe_folder_import");
  const [folderScanEnqueueError, setFolderScanEnqueueError] = useState(null);
  const [folderItems, setFolderItems] = useState(null); // editable rows, or null when no preview is active
  const [folderScanMeta, setFolderScanMeta] = useState(null); // {skipped, truncated, scanned_folder, error}
  const [folderConfirmBusy, setFolderConfirmBusy] = useState(false);
  const [folderConfirmError, setFolderConfirmError] = useState(null);

  useEffect(() => {
    if (!folderScanJob.result) return;
    const { items, skipped, truncated, scanned_folder, error } = folderScanJob.result;
    setFolderScanMeta({ skipped, truncated, scanned_folder, error });
    setFolderItems(
      (items || []).map((it) => ({
        filename: it.filename,
        relative_path: it.relative_path,
        status: it.status,
        recipe: it.recipe,
        error: it.error,
        title: it.recipe?.title || it.filename,
        included: it.status === "ok",
      }))
    );
    folderScanJob.clear();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [folderScanJob.result]);

  // Bulk import from a browser's exported bookmarks HTML. Mirrors the
  // folder importer's shape deliberately -- upload, preview every item,
  // confirm a chosen subset -- and reuses its confirm endpoint, which
  // already takes a plain list of recipes.
  const [showBookmarkImport, setShowBookmarkImport] = useState(false);
  const bookmarkFileRef = useRef(null);
  const [bookmarkFolders, setBookmarkFolders] = useState(null); // [{path,count}] once a file is read
  const [bookmarkFolder, setBookmarkFolder] = useState("");
  const [bookmarkTotal, setBookmarkTotal] = useState(0);
  const [bookmarkError, setBookmarkError] = useState(null);
  // Off by default. A URL that 404'd stays 404'd, and re-fetching the
  // whole failure set is what made batch 2 produce eight recipes where
  // batch 1 produced twenty-one.
  const [retryFailed, setRetryFailed] = useState(false);
  const bookmarkScanJob = useBackgroundJob("chef.job.recipe_bookmark_import");

  // Bookmark results feed the SAME review list the folder scan uses --
  // the two differ only in where the item came from, and one review UI
  // that both fill is one place to get right.
  //
  // MUST stay below `bookmarkScanJob`'s declaration. The dependency
  // array is built during render, so reading `bookmarkScanJob.result`
  // above the `const` is a temporal-dead-zone ReferenceError that
  // blanks the entire page -- which is exactly what shipped, because a
  // TDZ error is invisible to both `vite build` and eslint's defaults.
  // `no-use-before-define` is now on to make that structural.
  useEffect(() => {
    if (!bookmarkScanJob.result) return;
    const {
      items,
      skipped,
      truncated,
      already_imported: alreadyImported,
      known_bad: knownBad,
      remaining,
    } = bookmarkScanJob.result;
    setFolderScanMeta({
      skipped,
      truncated,
      scanned_folder: bookmarkFolder || "all bookmarks",
      error: null,
      alreadyImported,
      knownBad,
      remaining,
    });
    setFolderItems(
      (items || []).map((it) => ({
        filename: it.title,
        relative_path: it.folder_path ? `${it.folder_path} -- ${it.url}` : it.url,
        status: it.status,
        recipe: it.recipe,
        error: it.error,
        provenance: it.ingredient_provenance || null,
        title: it.recipe?.title || it.title,
        // "empty" rows are still editable and still savable -- the
        // household may know something the parser does not -- but they
        // are NOT ticked by default. A homepage that reported `parsed`
        // and arrived pre-ticked is how junk gets saved by reflex.
        included: it.status === "ok",
      }))
    );
    bookmarkScanJob.clear();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [bookmarkScanJob.result]);


  async function readBookmarkFolders() {
    setBookmarkError(null);
    setBookmarkFolders(null);
    const file = bookmarkFileRef.current?.files?.[0];
    if (!file) {
      setBookmarkError("Choose your exported bookmarks file first.");
      return;
    }
    const body = new FormData();
    body.append("file", file);
    try {
      const result = await api.post("/recipes/import-bookmarks/folders", body);
      setBookmarkFolders(result.folders);
      setBookmarkTotal(result.total);
      // Pre-select the folder that looks like the one they meant, rather
      // than making them find it in a list that includes every folder in
      // the browser.
      const likely = result.folders.find((f) => /recipe|food|cook/i.test(f.path));
      setBookmarkFolder(likely ? likely.path : "");
    } catch (e) {
      setBookmarkError(e.message);
    }
  }

  async function handleScanBookmarks() {
    setBookmarkError(null);
    bookmarkScanJob.clear();
    setFolderItems(null);
    const file = bookmarkFileRef.current?.files?.[0];
    if (!file) {
      setBookmarkError("Choose your exported bookmarks file first.");
      return;
    }
    const body = new FormData();
    body.append("file", file);
    if (bookmarkFolder) body.append("folder_path", bookmarkFolder);
    if (retryFailed) body.append("retry_failed", "true");
    try {
      const enqueued = await api.post("/recipes/import-bookmarks/scan", body);
      bookmarkScanJob.poll(enqueued.job_id);
    } catch (e) {
      setBookmarkError(e.message);
    }
  }

  async function handleScanFolder() {
    setFolderScanEnqueueError(null);
    setFolderConfirmError(null);
    folderScanJob.clear();
    setFolderItems(null);
    setFolderScanMeta(null);
    try {
      const enqueued = await api.post("/recipes/import-folder/scan", {});
      folderScanJob.poll(enqueued.job_id);
    } catch (e) {
      setFolderScanEnqueueError(e.message);
    }
  }

  function updateFolderItemField(index, field, value) {
    setFolderItems((rows) => rows.map((r, i) => (i === index ? { ...r, [field]: value } : r)));
  }

  async function confirmFolderImport() {
    const toCreate = folderItems
      .filter((r) => r.included && r.recipe)
      .map((r) => ({ ...r.recipe, title: r.title }));
    if (toCreate.length === 0) return;
    setFolderConfirmBusy(true);
    setFolderConfirmError(null);
    try {
      await api.post("/recipes/import-folder/confirm", { recipes: toCreate });
      setFolderItems(null);
      setFolderScanMeta(null);
      refresh();
    } catch (e) {
      setFolderConfirmError(e.message);
    } finally {
      setFolderConfirmBusy(false);
    }
  }

  function discardFolderImport() {
    setFolderItems(null);
    setFolderScanMeta(null);
    setFolderConfirmError(null);
  }

  async function refresh() {
    setLoading(true);
    setError(null);
    try {
      const params = new URLSearchParams();
      if (stapleOnly) params.set("is_staple", "true");
      if (search) params.set("search", search);
      if (sort !== "title") params.set("sort", sort);
      const qs = params.toString();
      const list = await api.get(`/recipes${qs ? `?${qs}` : ""}`);
      setRecipes(list);
    } catch (e) {
      setError(e.message);
    } finally {
      setLoading(false);
    }
  }

  useEffect(() => {
    refresh();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [stapleOnly, search, sort]);

  async function uploadImageIfNeeded(recipeId, imageFile) {
    if (!imageFile) return;
    const formData = new FormData();
    formData.append("file", imageFile);
    // Best-effort -- the recipe itself is already saved at this point, so
    // an image upload failure shouldn't be treated as the whole save
    // having failed. Surfaced via the page-level error banner instead of
    // blocking navigation/refresh.
    try {
      await api.post(`/recipes/${recipeId}/image`, formData);
    } catch (e) {
      setError(`Recipe saved, but the photo upload failed: ${e.message}`);
    }
  }

  async function handleCreate(payload, imageFile) {
    const created = await api.post("/recipes", payload);
    await uploadImageIfNeeded(created.id, imageFile);
    setShowAddForm(false);
    refresh();
  }

  async function submitImport(formData) {
    setEnqueueError(null);
    importJob.clear();
    setImportPreview(null);
    setImportWarnings(null);
    try {
      const enqueued = await api.post("/recipes/import", formData);
      importJob.poll(enqueued.job_id);
    } catch (e) {
      setEnqueueError(e.message);
    }
  }

  async function handleImportText() {
    if (!importText.trim()) return;
    const formData = new FormData();
    formData.append("text", importText);
    await submitImport(formData);
  }

  async function handleImportUrl() {
    if (!importUrl.trim()) return;
    const formData = new FormData();
    formData.append("url", importUrl.trim());
    await submitImport(formData);
  }

  async function handleImportFile(e) {
    const file = e.target.files?.[0];
    if (!file) return;
    const formData = new FormData();
    formData.append("file", file);
    await submitImport(formData);
    e.target.value = "";
  }

  async function confirmImport(editedPayload, imageFile) {
    const created = await api.post("/recipes", editedPayload);
    await uploadImageIfNeeded(created.id, imageFile);
    setImportPreview(null);
    setImportWarnings(null);
    setImportProvenance(null);
    setImportInstructionWarnings([]);
    setImportText("");
    setImportUrl("");
    refresh();
  }

  const visibleRecipes = applyFacets(recipes, facets);
  const visibleIds = visibleRecipes.map((r) => r.id);
  const selectedVisible = visibleIds.filter((id) => selectedIds.has(id));

  function toggleSelected(id) {
    setSelectedIds((current) => {
      const next = new Set(current);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });
  }

  // Select-all acts on what is ON SCREEN, not on the whole catalog. With
  // a filter active those are different things, and "delete everything
  // you cannot currently see" is not what anyone means by ticking the box
  // at the top of a filtered list.
  function toggleSelectAllVisible() {
    setSelectedIds((current) => {
      const next = new Set(current);
      if (selectedVisible.length === visibleIds.length) visibleIds.forEach((id) => next.delete(id));
      else visibleIds.forEach((id) => next.add(id));
      return next;
    });
  }

  async function deleteSelected() {
    const ids = [...selectedIds];
    if (ids.length === 0) return;
    // Irreversible and unbounded in blast radius, so it asks -- and names
    // the number, since the count is the thing someone would get wrong.
    if (!window.confirm(`Delete ${ids.length} recipe${ids.length === 1 ? "" : "s"}? This cannot be undone.`)) return;
    setDeleting(true);
    setError(null);
    try {
      const result = await api.post("/recipes/bulk-delete", { ids });
      if (result.missing?.length) {
        setError(`Deleted ${result.deleted}. ${result.missing.length} were already gone.`);
      }
      setSelectedIds(new Set());
      refresh();
    } catch (e) {
      setError(`Could not delete: ${e.message}`);
    } finally {
      setDeleting(false);
    }
  }


  return (
    <div>
      <div className="page-toolbar">
        <input
          placeholder="Search title or ingredient..."
          aria-label="Search recipes by title or ingredient"
          value={search}
          onChange={(e) => setSearch(e.target.value)}
        />
        <label className="inline">
          Sort
          <select value={sort} onChange={(e) => setSort(e.target.value)} aria-label="Sort recipes">
            <option value="title">Title (A-Z)</option>
            <option value="staples">Staples first</option>
            <option value="rating">Highest rated</option>
            <option value="newest">Recently added</option>
            <option value="oldest">Oldest first</option>
          </select>
        </label>
        <label className="checkbox-label inline">
          <input type="checkbox" checked={stapleOnly} onChange={(e) => setStapleOnly(e.target.checked)} />
          Staples only
        </label>
        <button className="btn btn-primary" onClick={() => setShowAddForm((v) => !v)}>
          {showAddForm ? "Close" : "+ Add recipe"}
        </button>
        <button className="btn btn-secondary" onClick={() => setShowFolderImport((v) => !v)}>
          {showFolderImport ? "Close" : "📁 Import from folder"}
        </button>
        <button className="btn btn-secondary" onClick={() => setShowBookmarkImport((v) => !v)}>
          🔖 Import from bookmarks
        </button>
      </div>

      {showAddForm && (
        <div className="card">
          <h3>New recipe</h3>
          <RecipeForm onSubmit={handleCreate} onCancel={() => setShowAddForm(false)} />
        </div>
      )}

      <div className="card">
        <h3>
          Import a recipe
          <InfoTip label="Recipe import" wikiEntry="recipe-import">
            A URL, pasted text, a PDF, a photo, or a whole browser bookmarks export. Structured data is read
            first where a site publishes it; the AI is the fallback, not the default. Nothing saves until you
            review it.
          </InfoTip>
        </h3>
        <p className="hint">
          From a URL, pasted text, a photo, or a PDF. Ads, stories, and other boilerplate are
          filtered out; useful substitutions/variations and the source citation are kept.
        </p>
        <div className="form-row">
          <input
            placeholder="https://example.com/some-recipe"
            value={importUrl}
            onChange={(e) => setImportUrl(e.target.value)}
            className="u-flex-1"
          />
          <button className="btn btn-secondary" onClick={handleImportUrl} disabled={importJob.busy || !importUrl.trim()}>
            {importJob.busy && <span className="busy-spinner" aria-hidden="true" />}
            {importJob.status === "queued" ? "Queued..." : importJob.busy ? "Fetching..." : "Import from URL"}
          </button>
        </div>
        <div className="form-row">
          <textarea
            rows={3}
            placeholder="...or paste a recipe's text here"
            value={importText}
            onChange={(e) => setImportText(e.target.value)}
            className="u-flex-1"
          />
        </div>
        <div className="form-actions">
          <button
            className="btn btn-secondary"
            onClick={handleImportText}
            disabled={importJob.busy || !importText.trim()}
          >
            {importJob.busy && <span className="busy-spinner" aria-hidden="true" />}
            {importJob.status === "queued" ? "Queued..." : importJob.busy ? "Parsing..." : "Parse text"}
          </button>
          <label className="btn btn-secondary file-btn">
            {importJob.busy && <span className="busy-spinner" aria-hidden="true" />}
            {importJob.status === "queued" ? "Queued..." : importJob.busy ? "Parsing..." : "Upload photo or PDF"}
            <input
              type="file"
              accept="image/*,application/pdf"
              onChange={handleImportFile}
              disabled={importJob.busy}
              hidden
            />
          </label>
        </div>
        {(enqueueError || importJob.error) && (
          <p className="error-text">Import failed: {enqueueError || importJob.error}</p>
        )}
      </div>

      {importPreview && (
        <div className="card">
          <h3>Review imported recipe</h3>
          <IngredientProvenance provenance={importProvenance} />
          {importInstructionWarnings.length > 0 && (
            <div className="provenance-note provenance-warn">
              <strong>Check these steps against the original</strong>
              <ul>
                {importInstructionWarnings.map((warning, i) => (
                  <li key={i}>{warning}</li>
                ))}
              </ul>
            </div>
          )}
          {importWarnings && (
            <RestrictionWarnings
              matches={importWarnings.matches}
              crossContactMatches={importWarnings.crossContactMatches}
              selfDeclaredFreeMatches={importWarnings.selfDeclaredFreeMatches}
              title="This recipe's ingredients conflict with a household restriction"
            />
          )}
          <RecipeForm
            initial={importPreview}
            importProvenance={importProvenance}
            onSubmit={confirmImport}
            onCancel={() => {
              setImportPreview(null);
              setImportWarnings(null);
              setImportProvenance(null);
              setImportInstructionWarnings([]);
            }}
          />
        </div>
      )}

      {showBookmarkImport && (
        <div className="card">
          <h3>Import from bookmarks</h3>
          <p className="hint">
            Export your bookmarks from your browser as an HTML file (Chrome and Edge: Bookmarks &gt; Bookmark
            manager &gt; ⋮ &gt; Export; Firefox: Bookmarks &gt; Manage bookmarks &gt; Import and Backup &gt; Export
            to HTML), then pick the folder your recipes are in. Each one is fetched and parsed the same way a
            single URL import is -- pages that publish structured recipe data cost no AI time at all. Nothing is
            saved until you review and confirm below.
          </p>
          <div className="form-row">
            <label>
              Bookmarks file
              <input ref={bookmarkFileRef} type="file" accept=".html,.htm,text/html" onChange={readBookmarkFolders} />
            </label>
            {bookmarkFolders && (
              <label>
                Folder ({bookmarkTotal} bookmark{bookmarkTotal === 1 ? "" : "s"} in the file)
                <select value={bookmarkFolder} onChange={(e) => setBookmarkFolder(e.target.value)}>
                  <option value="">Everything</option>
                  {bookmarkFolders.map((f) => (
                    <option key={f.path} value={f.path}>
                      {f.path} ({f.count})
                    </option>
                  ))}
                </select>
              </label>
            )}
          </div>
          <label className="checkbox-label inline">
            <input type="checkbox" checked={retryFailed} onChange={(e) => setRetryFailed(e.target.checked)} />
            Retry URLs that failed before (404s, dead links, pages with no recipe on them)
          </label>
          <div className="form-actions">
            <button
              className="btn btn-secondary"
              onClick={handleScanBookmarks}
              disabled={bookmarkScanJob.busy || !bookmarkFolders}
            >
              {bookmarkScanJob.busy && <span className="busy-spinner" aria-hidden="true" />}
              {bookmarkScanJob.status === "queued"
                ? "Queued..."
                : bookmarkScanJob.busy
                  ? "Importing..."
                  : "Import these bookmarks"}
            </button>
          </div>
          {(bookmarkError || bookmarkScanJob.error) && (
            <p className="error-text">Bookmark import failed: {bookmarkError || bookmarkScanJob.error}</p>
          )}
        </div>
      )}

      {showFolderImport && (
        <div className="card">
          <h3>Import from folder</h3>
          <p className="hint">
            Scans the folder configured in <a href="#/settings">Settings &gt; Integrations</a> ("Recipe import
            folder path" -- e.g. a mounted OneDrive-synced folder) for recipe files (.txt, .md, .pdf, .json/.jsonld,
            .html/.htm) and parses each one, the same way a single upload does. Nothing is saved until you review
            and confirm below.
          </p>
          <div className="form-actions">
            <button className="btn btn-secondary" onClick={handleScanFolder} disabled={folderScanJob.busy}>
              {folderScanJob.busy && <span className="busy-spinner" aria-hidden="true" />}
              {folderScanJob.status === "queued" ? "Queued..." : folderScanJob.busy ? "Scanning..." : "Scan folder"}
            </button>
          </div>
          {(folderScanEnqueueError || folderScanJob.error) && (
            <p className="error-text">Folder scan failed: {folderScanEnqueueError || folderScanJob.error}</p>
          )}
        </div>
      )}

      {folderScanMeta?.error && <p className="error-text">{folderScanMeta.error}</p>}

      {folderItems && (
        <div className="card">
          <h3>Review folder import</h3>
          {folderScanMeta?.scanned_folder && <p className="hint">Scanned: {folderScanMeta.scanned_folder}</p>}
          {/* A bookmarks export is routinely larger than one scan's cap,
              so the run is designed to be repeated: anything already
              imported is dropped before the cap, and each upload of the
              same file takes the next batch. This line is what makes that
              loop obvious instead of looking like the import gave up. */}
          {(folderScanMeta?.alreadyImported > 0 || folderScanMeta?.knownBad > 0 || folderScanMeta?.remaining > 0) && (
            <p className="hint">
              {folderScanMeta.alreadyImported > 0 &&
                `${folderScanMeta.alreadyImported} already in your recipes and skipped without re-fetching. `}
              {folderScanMeta.knownBad > 0 &&
                `${folderScanMeta.knownBad} skipped because a previous run could not use them -- tick "Retry URLs that failed before" to try again. `}
              {folderScanMeta.remaining > 0
                ? `${folderScanMeta.remaining} still to go -- confirm these, then upload the same file again to continue.`
                : "That is the whole file."}
            </p>
          )}
          {folderScanMeta?.skipped?.length > 0 && folderScanMeta.remaining === undefined && (
            <p className="hint">
              Skipped {folderScanMeta.skipped.length} file(s) (too large): {folderScanMeta.skipped.map((s) => s[0].split("/").pop()).join(", ")}
            </p>
          )}
          {folderItems.length === 0 ? (
            <p>
              {folderScanMeta?.alreadyImported > 0
                ? `Nothing new -- all ${folderScanMeta.alreadyImported} of these are already in your recipes.`
                : "No supported recipe files found in that folder."}
            </p>
          ) : (
            <>
              <table className="data-table import-review-table">
                <thead>
                  <tr>
                    <th></th>
                    <th>File</th>
                    <th>Title</th>
                    <th>Ingredients</th>
                    <th>Checked?</th>
                    <th>Status</th>
                  </tr>
                </thead>
                <tbody>
                  {folderItems.map((row, i) => (
                    <tr key={row.relative_path}>
                      <td data-label="Include">
                        <input
                          type="checkbox"
                          checked={row.included}
                          disabled={!row.recipe}
                          onChange={(e) => updateFolderItemField(i, "included", e.target.checked)}
                        />
                      </td>
                      <td data-label="File" className="import-review-source">{row.relative_path}</td>
                      <td data-label="Title">
                        {row.recipe ? (
                          <input value={row.title} onChange={(e) => updateFolderItemField(i, "title", e.target.value)} />
                        ) : (
                          "—"
                        )}
                      </td>
                      <td data-label="Ingredients">{row.recipe ? row.recipe.ingredients.length : "—"}</td>
                      <td data-label="Checked?">
                        <span className={`tag ${PROVENANCE_TAG[row.provenance?.path]?.className || ""}`}>
                          {PROVENANCE_TAG[row.provenance?.path]?.label || "—"}
                        </span>
                      </td>
                      <td data-label="Status">
                        {row.status === "ok" ? (
                          <span className="tag">parsed</span>
                        ) : row.status === "empty" ? (
                          <span className="tag tag-warning" title={row.error}>
                            no ingredients
                          </span>
                        ) : (
                          <span className="error-text">{row.error}</span>
                        )}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
              {folderConfirmError && <p className="error-text">{folderConfirmError}</p>}
              <div className="form-actions">
                <button
                  className="btn btn-primary"
                  onClick={confirmFolderImport}
                  disabled={folderConfirmBusy || folderItems.filter((r) => r.included && r.recipe).length === 0}
                >
                  {folderConfirmBusy
                    ? "Adding..."
                    : `Add ${folderItems.filter((r) => r.included && r.recipe).length} recipe(s)`}
                </button>
                <button className="btn btn-secondary" onClick={discardFolderImport} disabled={folderConfirmBusy}>
                  Discard
                </button>
              </div>
            </>
          )}
        </div>
      )}

      {error && <p className="error-text">{error}</p>}
      {!loading && recipes.length > 0 && (
        <RecipeFacetFilter
          recipes={recipes}
          value={facets}
          onChange={setFacets}
          matchCount={visibleRecipes.length}
        />
      )}
      {loading ? (
        <p>Loading recipes...</p>
      ) : recipes.length === 0 ? (
        <p>No recipes yet. Add one, or import from text/photo/PDF above.</p>
      ) : visibleRecipes.length === 0 ? (
        <p>
          No recipes match these filters.{" "}
          <button className="btn-link" onClick={() => setFacets(emptySelection())}>
            Clear them
          </button>{" "}
          to see all {recipes.length}.
        </p>
      ) : (
        <>
          <div className="recipe-bulk-bar">
            <label className="checkbox-label inline">
              <input
                type="checkbox"
                checked={visibleIds.length > 0 && selectedVisible.length === visibleIds.length}
                // Some-but-not-all reads as a third state, and a plain
                // tick claiming "all" when it is not is how someone
                // deletes more than they meant to.
                ref={(el) => {
                  if (el) el.indeterminate = selectedVisible.length > 0 && selectedVisible.length < visibleIds.length;
                }}
                onChange={toggleSelectAllVisible}
              />
              Select all {visibleIds.length}
            </label>
            {selectedIds.size > 0 && (
              <>
                <span className="hint">{selectedIds.size} selected</span>
                <button className="btn btn-secondary" onClick={() => setSelectedIds(new Set())} disabled={deleting}>
                  Clear selection
                </button>
                <button className="btn btn-delete-selected" onClick={deleteSelected} disabled={deleting}>
                  {deleting ? "Deleting..." : `Delete ${selectedIds.size}`}
                </button>
              </>
            )}
          </div>
          <ul className="recipe-list">
          {visibleRecipes.map((r) => {
            // The evidence behind each derived tag, so a chip can explain
            // itself on hover rather than asserting something the
            // household has no way to check. See smart_tag_service.
            const bases = derivedTagBases(r);
            return (
              <li key={r.id} className="recipe-list-item recipe-list-item-with-image">
                <input
                  type="checkbox"
                  className="recipe-select"
                  checked={selectedIds.has(r.id)}
                  onChange={() => toggleSelected(r.id)}
                  aria-label={`Select ${r.title}`}
                />
                {r.image_path && (
                  <img className="recipe-thumb" src={`${backendOrigin}/api/recipes/${r.id}/image`} alt="" />
                )}
                <div>
                  <Link to={`/recipes/${r.id}`}>
                    <strong>{r.title}</strong>
                  </Link>
                  {/* A flag, never a clearance. The chip appears when an
                      ingredient MATCHED a household restriction; its absence
                      means nothing matched, which is not the same as nothing
                      being there -- same rule the derived-tag chips and the
                      exclusion filter follow. The detail page shows which
                      ingredient and why. */}
                  {r.has_restriction_conflict && (
                    <span className="tag tag-warning" title="An ingredient matches a household dietary restriction">
                      ⚠ restricted ingredient
                    </span>
                  )}
                  {r.is_staple && <span className="tag">★ staple</span>}
                  {r.rating != null && <span className="tag">{"★".repeat(r.rating)}</span>}
                  <span className="tag">{r.default_servings} servings</span>
                  {(r.tags || []).map((t) => (
                    <span className="tag" key={t}>
                      {t}
                    </span>
                  ))}
                  {/* Derived tags are styled apart from the editable ones
                      above deliberately: one set is what somebody said
                      about this recipe, the other is what the app worked
                      out from its ingredients, and a household deciding
                      what to cook should be able to tell which is which
                      without clicking anything. */}
                  {(r.derived_tags || []).map((d) => (
                    <span
                      className="tag tag-derived"
                      key={d.tag}
                      title={bases.get(d.tag) ? `Worked out from: ${bases.get(d.tag)}` : undefined}
                    >
                      {derivedTagLabel(d.tag)}
                    </span>
                  ))}
                </div>
              </li>
            );
          })}
          </ul>
        </>
      )}
    </div>
  );
}
