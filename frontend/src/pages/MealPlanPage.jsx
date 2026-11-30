import { useEffect, useState } from "react";
import { api, backendOrigin } from "../api";
import DietQualityPanel from "../components/DietQualityPanel";
import GroceryListPanel from "../components/GroceryListPanel";
import MealPlanEntryRow from "../components/MealPlanEntryRow";
import NutritionSummaryPanel from "../components/NutritionSummaryPanel";
import RestrictionWarnings from "../components/RestrictionWarnings";
import InfoTip from "../components/InfoTip";
import { useBackgroundJob } from "../hooks/useBackgroundJob";
import { formatDate, toIsoDate } from "../utils/datetime";

const DAY_NAMES = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"];
const MEAL_TYPES = ["breakfast", "lunch", "dinner", "snack"];

/** The Monday of the current week, or today if today is already Monday --
 * a sensible default for "week starting". */
function defaultWeekStart() {
  const d = new Date();
  const day = d.getDay(); // 0=Sun..6=Sat
  const diff = day === 0 ? 1 : day === 1 ? 0 : 8 - day;
  d.setDate(d.getDate() + diff);
  // toIsoDate, not toISOString().slice(0, 10): the latter serializes in
  // UTC, so west of Greenwich an evening visit returned the NEXT day
  // (Capstone review 2026-08-16 -- see utils/datetime.js).
  return toIsoDate(d);
}

function emptyGuidance() {
  return DAY_NAMES.map(() => ({ tags: "", notes: "" }));
}

export default function MealPlanPage() {
  const [plans, setPlans] = useState([]);
  const [selectedPlanId, setSelectedPlanId] = useState(null);
  const [recipeCatalog, setRecipeCatalog] = useState([]);
  const [kitchenProfiles, setKitchenProfiles] = useState([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState(null);
  const [refreshKey, setRefreshKey] = useState(0);

  const [showGenerateForm, setShowGenerateForm] = useState(false);
  const [showGuidance, setShowGuidance] = useState(false);
  const [weekStartDate, setWeekStartDate] = useState(defaultWeekStart());
  const [mealTypes, setMealTypes] = useState({ breakfast: false, lunch: false, dinner: true, snack: false });
  const [householdSize, setHouseholdSize] = useState("");
  const [kitchenProfileId, setKitchenProfileId] = useState("");
  const [notes, setNotes] = useState("");
  const [guidance, setGuidance] = useState(emptyGuidance());
  // Backlog B5.2 -- prep-day / batch-cooking mode, "" means off.
  const [prepDay, setPrepDay] = useState("");
  // POST /meal-plans/generate enqueues a background job (see
  // meal_plan.py's generate_meal_plan) rather than blocking for the full
  // Ollama generation. generateEnqueueError covers
  // a failure to even create the job (e.g. a network hiccup on the
  // initial POST); generateJob.error covers the job itself failing.
  const generateJob = useBackgroundJob("chef.job.meal_plan_generate");
  const [generateEnqueueError, setGenerateEnqueueError] = useState(null);
  const generating = generateJob.busy;

  const [preview, setPreview] = useState(null); // { entries: [...], meta: {...} }
  // Plans from another assistant (Gemini etc.): copy Chef's brief out, paste its JSON reply back in.
  const [showExternal, setShowExternal] = useState(false);
  const [externalText, setExternalText] = useState("");
  const [externalBusy, setExternalBusy] = useState(false);
  const [externalError, setExternalError] = useState(null);
  const [briefHealthFlags, setBriefHealthFlags] = useState(false);
  const [briefCopied, setBriefCopied] = useState(null);
  const [importWarnings, setImportWarnings] = useState([]);
  const [saving, setSaving] = useState(false);
  const [saveError, setSaveError] = useState(null);

  async function refresh() {
    setLoading(true);
    setError(null);
    try {
      const [planList, recipes, kitchens] = await Promise.all([
        api.get("/meal-plans"),
        api.get("/recipes"),
        api.get("/kitchen-profiles"),
      ]);
      setPlans(planList);
      setRecipeCatalog(recipes);
      setKitchenProfiles(kitchens);
      const activeKitchen = kitchens.find((k) => k.is_active);
      if (activeKitchen && !kitchenProfileId) setKitchenProfileId(String(activeKitchen.id));
      if (planList.length > 0 && selectedPlanId === null) {
        setSelectedPlanId(planList[0].id);
      }
    } catch (e) {
      setError(e.message);
    } finally {
      setLoading(false);
    }
  }

  useEffect(() => {
    refresh();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const selectedPlan = plans.find((p) => p.id === selectedPlanId) || null;

  async function refreshPlans(keepSelected) {
    const planList = await api.get("/meal-plans");
    setPlans(planList);
    if (!keepSelected && planList.length > 0) setSelectedPlanId(planList[0].id);
    setRefreshKey((k) => k + 1);
  }

  function updateGuidance(dayIndex, field, value) {
    setGuidance((g) => g.map((row, i) => (i === dayIndex ? { ...row, [field]: value } : row)));
  }

  async function handleGenerate(e) {
    e.preventDefault();
    setGenerateEnqueueError(null);
    generateJob.clear();
    setPreview(null);
    try {
      const selectedMealTypes = MEAL_TYPES.filter((m) => mealTypes[m]);
      const entryGuidance = guidance
        .map((row, day_of_week) => ({
          day_of_week,
          meal_type: selectedMealTypes[0] || "dinner",
          tags: row.tags.split(",").map((t) => t.trim()).filter(Boolean),
          notes: row.notes.trim() || null,
        }))
        .filter((g) => g.tags.length > 0 || g.notes);

      const enqueued = await api.post("/meal-plans/generate", {
        week_start_date: weekStartDate,
        meal_types: selectedMealTypes.length ? selectedMealTypes : ["dinner"],
        household_size: householdSize === "" ? null : Number(householdSize),
        kitchen_profile_id: kitchenProfileId === "" ? null : Number(kitchenProfileId),
        entry_guidance: entryGuidance,
        notes: notes.trim() || null,
        prep_day: prepDay === "" ? null : Number(prepDay),
      });
      generateJob.poll(enqueued.job_id);
    } catch (e) {
      setGenerateEnqueueError(e.message);
    }
  }

  // Runs once the enqueued generation job finishes -- builds the same
  // editable preview shape the old synchronous handler built inline.
  // The editable review state for a plan preview -- from a generation job
  // OR from an imported plan, so both go through the same review step.
  function previewFromResult(result) {
    return {
      meta: {
        week_start_date: result.plan.week_start_date,
        household_size_snapshot: result.plan.household_size_snapshot,
        kitchen_profile_id: result.plan.kitchen_profile_id,
      },
      entries: result.plan.entries.map((e) => ({
        day_of_week: e.day_of_week,
        meal_type: e.meal_type,
        servings: e.servings,
        requested_tags: (e.requested_tags || []).join(", "),
        is_indulgence: e.is_indulgence,
        notes: e.notes || "",
        selection: e.recipe_id != null ? String(e.recipe_id) : e.new_recipe ? "new" : "",
        new_recipe: e.new_recipe,
        // Backlog B3.1 -- attached during generation preview by
        // meal_plan_service.attach_restriction_warnings, informational
        // only at this stage (the entry isn't saved yet).
        restriction_warnings: e.restriction_warnings || [],
        cross_contact_warnings: e.cross_contact_warnings || [],
        self_declared_free_warnings: e.self_declared_free_warnings || [],
        // 2026-09-13 -- generation's own leftover proposal (day_of_week/
        // meal_type of an earlier slot in this same plan, since neither
        // has a real id yet). Passed straight through to POST /meal-plans
        // unedited -- create_meal_plan resolves it to a real
        // leftover_of_entry_id once every entry in the batch has one.
        leftover_of_day_of_week: e.leftover_of_day_of_week ?? null,
        leftover_of_meal_type: e.leftover_of_meal_type ?? null,
      })),
    };
  }

  useEffect(() => {
    if (!generateJob.result) return;
    setPreview(previewFromResult(generateJob.result));
    generateJob.clear();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [generateJob.result]);

  async function copyBrief() {
    setBriefCopied(null);
    try {
      const { text } = await api.get(`/system/gemini-brief?include_health_flags=${briefHealthFlags}`);
      try {
        await navigator.clipboard.writeText(text);
        setBriefCopied("Copied. Paste it into Gemini (or any assistant) as your first message.");
      } catch {
        // Clipboard needs a secure context; fall back to showing the text to copy by hand.
        setExternalText("");
        window.prompt("Copy this brief (Ctrl+C), then paste it into the assistant:", text);
        setBriefCopied("Brief shown for manual copy.");
      }
    } catch (e) {
      setBriefCopied(`Could not build the brief: ${e.message}`);
    }
  }

  async function handleExternalImport(e) {
    e.preventDefault();
    setExternalError(null);
    setImportWarnings([]);
    // A failed paste must not leave the previous paste's review card on screen,
    // where it would look like this paste produced a plan.
    setPreview(null);
    setExternalBusy(true);
    try {
      const result = await api.post("/meal-plans/import-external", {
        text: externalText,
        week_start_date: weekStartDate || null,
      });
      setPreview(previewFromResult(result));
      setImportWarnings(result.import_warnings || []);
    } catch (err) {
      // The server's own sentence, without the leading status code.
      setExternalError(typeof err.detail === "string" ? err.detail : err.message);
    } finally {
      setExternalBusy(false);
    }
  }

  function updatePreviewEntry(index, field, value) {
    setPreview((p) => ({ ...p, entries: p.entries.map((e, i) => (i === index ? { ...e, [field]: value } : e)) }));
  }

  async function handleSavePlan() {
    if (!preview) return;
    setSaving(true);
    setSaveError(null);
    try {
      const payload = {
        week_start_date: preview.meta.week_start_date,
        household_size_snapshot: preview.meta.household_size_snapshot,
        kitchen_profile_id: preview.meta.kitchen_profile_id,
        status: "draft",
        entries: preview.entries.map((e) => ({
          day_of_week: e.day_of_week,
          meal_type: e.meal_type,
          servings: Number(e.servings) || 1,
          requested_tags: e.requested_tags.split(",").map((t) => t.trim()).filter(Boolean),
          is_indulgence: !!e.is_indulgence,
          notes: e.notes || null,
          recipe_id: e.selection && e.selection !== "new" ? Number(e.selection) : null,
          new_recipe: e.selection === "new" ? e.new_recipe : null,
          leftover_of_day_of_week: e.leftover_of_day_of_week ?? null,
          leftover_of_meal_type: e.leftover_of_meal_type ?? null,
        })),
      };
      const created = await api.post("/meal-plans", payload);
      setPreview(null);
      setShowGenerateForm(false);
      const recipes = await api.get("/recipes");
      setRecipeCatalog(recipes);
      setSelectedPlanId(created.id);
      await refreshPlans(true);
      setSelectedPlanId(created.id);
    } catch (e) {
      setSaveError(e.message);
    } finally {
      setSaving(false);
    }
  }

  async function handleDeletePlan(planId) {
    if (!window.confirm("Delete this meal plan?")) return;
    await api.del(`/meal-plans/${planId}`);
    setSelectedPlanId(null);
    await refreshPlans(false);
  }

  function onEntryChanged() {
    refreshPlans(true);
  }

  return (
    <div>
      <div className="page-toolbar">
        {plans.length > 0 && (
          <select
            value={selectedPlanId ?? ""}
            aria-label="Select meal plan week"
            onChange={(e) => setSelectedPlanId(Number(e.target.value))}
          >
            {plans.map((p) => (
              <option key={p.id} value={p.id}>
                Week of {formatDate(p.week_start_date)} ({p.status})
              </option>
            ))}
          </select>
        )}
        <button className="btn btn-primary" onClick={() => setShowGenerateForm((v) => !v)}>
          {showGenerateForm ? "Close" : "+ Generate a weekly plan"}
        </button>
      </div>

      {error && <p className="error-text">{error}</p>}

      {showGenerateForm && (
        <div className="card">
          <h3>
            Generate a weekly meal plan
            <InfoTip label="Meal plan generation" wikiEntry="meal-plan-generation">
              Built from your household, restrictions, the food closest to expiring, your saved recipes, your
              kitchen equipment and any active knowledge files. The per-day guidance boxes steer it far more
              reliably than editing the result afterwards.
            </InfoTip>
          </h3>
          <p className="hint">
            The chef will favor ingredients expiring soon or flagged as priority in your inventory, reuse
            staple recipes where they fit, and respect your household's dietary preferences and current
            kitchen setup.
          </p>
          <form onSubmit={handleGenerate}>
            <div className="form-row">
              <label>
                Week starting
                <input type="date" value={weekStartDate} onChange={(e) => setWeekStartDate(e.target.value)} required />
              </label>
              <label>
                Household size (optional override)
                <input
                  type="number"
                  min="1"
                  placeholder="use household default"
                  value={householdSize}
                  onChange={(e) => setHouseholdSize(e.target.value)}
                />
              </label>
              <label>
                Kitchen setup
                <select value={kitchenProfileId} onChange={(e) => setKitchenProfileId(e.target.value)}>
                  <option value="">(household default)</option>
                  {kitchenProfiles.map((k) => (
                    <option key={k.id} value={k.id}>
                      {k.name}
                      {k.is_active ? " (active)" : ""}
                    </option>
                  ))}
                </select>
              </label>
            </div>

            <fieldset>
              <legend>Meals to plan</legend>
              <div className="form-row">
                {MEAL_TYPES.map((m) => (
                  <label className="checkbox-label inline" key={m}>
                    <input
                      type="checkbox"
                      checked={mealTypes[m]}
                      onChange={(e) => setMealTypes((mt) => ({ ...mt, [m]: e.target.checked }))}
                    />
                    {m}
                  </label>
                ))}
              </div>
            </fieldset>

            <label>
              Notes for the chef (optional)
              <textarea
                rows={2}
                placeholder="e.g. going camping Saturday, keep Friday flexible for leftovers"
                value={notes}
                onChange={(e) => setNotes(e.target.value)}
              />
            </label>

            <label>
              Prep day / batch-cooking mode (optional)
              <select value={prepDay} onChange={(e) => setPrepDay(e.target.value)}>
                <option value="">Off -- plan each meal independently</option>
                {DAY_NAMES.map((day, i) => (
                  <option key={day} value={i}>
                    {day} -- batch-cook base components, reuse them later in the week
                  </option>
                ))}
              </select>
              <span className="hint">
                Batches a few reusable components (a grain, a protein, a roasted vegetable) on the chosen
                day, then favors fast-assembly recipes the rest of the week that build on them -- fewer full
                cook sessions, not necessarily identical repeated meals.
              </span>
            </label>

            <button type="button" className="btn-link" onClick={() => setShowGuidance((v) => !v)}>
              {showGuidance ? "Hide" : "Show"} per-day guidance (quick, portable, non-refrigerated, etc.)
            </button>
            {showGuidance && (
              <fieldset>
                <legend>Per-day guidance (applies to the first checked meal type above)</legend>
                {DAY_NAMES.map((day, i) => (
                  <div className="form-row" key={day}>
                    <span className="day-guidance-label">{day}</span>
                    <input
                      placeholder="tags, e.g. quick, portable"
                      aria-label={`${day} guidance tags`}
                      value={guidance[i].tags}
                      onChange={(e) => updateGuidance(i, "tags", e.target.value)}
                    />
                    <input
                      placeholder="notes, e.g. picnic lunch"
                      aria-label={`${day} guidance notes`}
                      value={guidance[i].notes}
                      onChange={(e) => updateGuidance(i, "notes", e.target.value)}
                    />
                  </div>
                ))}
              </fieldset>
            )}

            <div className="form-actions">
              <button className="btn btn-primary" type="submit" disabled={generating}>
                {generating && <span className="busy-spinner" aria-hidden="true" />}
                {generateJob.status === "queued" ? "Queued..." : generating ? "Thinking..." : "Generate plan"}
              </button>
            </div>
            {(generateEnqueueError || generateJob.error) && (
              <p className="error-text">{generateEnqueueError || generateJob.error}</p>
            )}
          </form>
        </div>
      )}

      <div className="card" data-tour="gemini-panel">
        <div className="page-toolbar">
          <h3 className="u-no-margin">
            Plan with another assistant (Gemini, etc.)
            <InfoTip label="Plan with another assistant" wikiEntry="external-plan">
              Copy a brief of your household (restrictions first) into Gemini, ask it for a plan, and paste its
              reply here. You review everything before it is saved, and every ingredient is checked against your
              restrictions.
            </InfoTip>
          </h3>
          <button type="button" className="btn-link" onClick={() => setShowExternal((v) => !v)}>
            {showExternal ? "Hide" : "Show"}
          </button>
        </div>
        {showExternal && (
          <>
            <ol className="hint">
              <li>Copy the brief and paste it into the assistant as your first message.</li>
              <li>Ask it for a week's plan. It is told to answer in a format Chef can read.</li>
              <li>Paste its reply below and press Preview. Nothing is saved until you confirm.</li>
            </ol>
            <div className="form-row">
              <button type="button" className="btn btn-secondary" onClick={copyBrief}>
                Copy household brief
              </button>
              <label className="inline-check">
                <input
                  type="checkbox"
                  checked={briefHealthFlags}
                  onChange={(e) => setBriefHealthFlags(e.target.checked)}
                />
                Include which lab tests are out of range (no numbers)
              </label>
            </div>
            {briefHealthFlags && (
              <p className="hint">
                This adds test names such as &quot;LDL cholesterol (high)&quot; to the text you paste, so it goes
                wherever you paste it (for Gemini, to Google under that account). Leave it off unless everyone
                the brief covers is comfortable with that.
              </p>
            )}
            {briefCopied && <p className="hint">{briefCopied}</p>}
            <form onSubmit={handleExternalImport}>
              <label>
                The assistant&apos;s reply
                <textarea
                  rows={6}
                  placeholder='{"chef_plan": 1, "week_start": "2026-12-07", "entries": [ ... ]}'
                  value={externalText}
                  onChange={(e) => setExternalText(e.target.value)}
                />
              </label>
              <p className="hint">
                If the reply names a <code>week_start</code> that week is used; otherwise the week starting{" "}
                {weekStartDate} (set above in the generate form).
              </p>
              <div className="form-actions">
                <button className="btn btn-primary" type="submit" disabled={externalBusy || externalText.trim().length < 2}>
                  {externalBusy ? "Reading..." : "Preview import"}
                </button>
              </div>
              {externalError && <p className="error-text">{externalError}</p>}
            </form>
          </>
        )}
      </div>

      {preview && (
        <div className="card">
          <h3>Review generated plan</h3>
          {importWarnings.length > 0 && (
            <div>
              {importWarnings.map((w) => (
                <p key={w} className="hint bloodwork-warning">
                  ⚠ {w}
                </p>
              ))}
            </div>
          )}
          <p className="hint">
            Swap any slot to a different catalog recipe, adjust servings, or leave the AI's proposed new
            recipe as-is. Nothing is saved until you confirm below.
          </p>
          {preview.entries.map((entry, i) => (
            <div key={i}>
              <div className="form-row preview-entry-row">
                <span className="preview-entry-label">
                  {DAY_NAMES[entry.day_of_week]} <span className="tag">{entry.meal_type}</span>
                  {entry.leftover_of_day_of_week != null && entry.leftover_of_meal_type != null && (
                    <span
                      className="tag"
                      title="Proposed by generation -- confirm the plan as-is to link it, or clear the recipe selection above to skip"
                    >
                      leftovers of {DAY_NAMES[entry.leftover_of_day_of_week]} {entry.leftover_of_meal_type}
                    </span>
                  )}
                </span>
                <select
                  value={entry.selection}
                  aria-label={`Recipe for ${DAY_NAMES[entry.day_of_week]} ${entry.meal_type} (preview)`}
                  onChange={(e) => updatePreviewEntry(i, "selection", e.target.value)}
                >
                  <option value="">-- no recipe --</option>
                  {entry.new_recipe && <option value="new">New: {entry.new_recipe.title}</option>}
                  {recipeCatalog.map((r) => (
                    <option key={r.id} value={r.id}>
                      {r.title}
                    </option>
                  ))}
                </select>
                <input
                  type="number"
                  min="1"
                  aria-label={`Servings for ${DAY_NAMES[entry.day_of_week]} ${entry.meal_type} (preview)`}
                  value={entry.servings}
                  onChange={(e) => updatePreviewEntry(i, "servings", e.target.value)}
                  className="input-servings"
                />
                <input
                  placeholder="tags"
                  aria-label={`Requested tags for ${DAY_NAMES[entry.day_of_week]} ${entry.meal_type} (preview)`}
                  value={entry.requested_tags}
                  onChange={(e) => updatePreviewEntry(i, "requested_tags", e.target.value)}
                />
                <label className="checkbox-label inline">
                  <input
                    type="checkbox"
                    checked={entry.is_indulgence}
                    onChange={(e) => updatePreviewEntry(i, "is_indulgence", e.target.checked)}
                  />
                  indulgence
                </label>
              </div>
              <RestrictionWarnings
                matches={entry.restriction_warnings}
                crossContactMatches={entry.cross_contact_warnings}
                selfDeclaredFreeMatches={entry.self_declared_free_warnings}
              />
            </div>
          ))}
          <div className="form-actions">
            <button className="btn btn-primary" onClick={handleSavePlan} disabled={saving}>
              {saving ? "Saving..." : "Confirm & save plan"}
            </button>
            <button className="btn btn-secondary" onClick={() => setPreview(null)} disabled={saving}>
              Discard
            </button>
          </div>
          {saveError && <p className="error-text">{saveError}</p>}
        </div>
      )}

      {loading ? (
        <p>Loading meal plans...</p>
      ) : !selectedPlan ? (
        <p>No meal plans yet. Generate one above to get started.</p>
      ) : (
        <>
          <div className="card">
            <div className="page-toolbar">
              <h3 className="u-no-margin">
                Week of {formatDate(selectedPlan.week_start_date)} <span className="tag">{selectedPlan.status}</span>
              </h3>
              <a
                className="btn-link"
                href={`${backendOrigin}/api/meal-plans/${selectedPlan.id}/calendar.ics`}
                title="Download or subscribe to this plan as an iCalendar feed"
              >
                Calendar (.ics)
              </a>
              <button className="btn-link btn-link-danger" onClick={() => handleDeletePlan(selectedPlan.id)}>
                Delete plan
              </button>
            </div>
            {selectedPlan.entries.length === 0 ? (
              <p>This plan has no meal slots yet.</p>
            ) : (
              <div className="meal-entry-grid">
                {selectedPlan.entries.map((entry) => (
                  <MealPlanEntryRow
                    key={entry.id}
                    entry={entry}
                    planId={selectedPlan.id}
                    recipeCatalog={recipeCatalog}
                    allEntries={selectedPlan.entries}
                    onChanged={onEntryChanged}
                  />
                ))}
              </div>
            )}
          </div>

          <NutritionSummaryPanel planId={selectedPlan.id} refreshKey={refreshKey} />

          <DietQualityPanel planId={selectedPlan.id} refreshKey={refreshKey} />

          <GroceryListPanel planId={selectedPlan.id} refreshKey={refreshKey} />
        </>
      )}
    </div>
  );
}
