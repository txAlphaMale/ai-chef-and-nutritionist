import { useEffect, useState } from "react";
import { api } from "../api";
import KnowledgeFilesPanel from "../components/KnowledgeFilesPanel";
import TrendChart from "../components/TrendChart";
import InfoTip from "../components/InfoTip";
import { useBackgroundJob } from "../hooks/useBackgroundJob";
import { formatDate, todayIso } from "../utils/datetime";
import { kgToLbs, lbsToKg } from "../utils/units";
import { EXTRA_LAB_FIELDS } from "../utils/healthFields";
import ResultsOverview from "../components/ResultsOverview";

// Health is long, so it is split into sub-tabs (same look as Settings).
const HEALTH_TABS = [
  { key: "overview", label: "Overview" },
  { key: "metrics", label: "Log & trends" },
  { key: "import", label: "Import results" },
  { key: "household", label: "Household" },
  { key: "knowledge", label: "Knowledge files" },
];
const HEALTH_TAB_STORAGE_KEY = "chefHealthTab";



// birth_date, not age (2026-08-18). A stored age is wrong the day after
// it is entered and nothing would ever say so -- it quietly skews the DRI
// targets that are the whole reason this is collected. The API still
// RETURNS `age`, computed from the birth date, for display.
const emptyMemberForm = {
  name: "",
  birth_date: "",
  height_cm: "",
  sex: "",
  activity_level: "",
  notes: "",
  dietary_pattern: "",
  net_carb_limit_g: "",
  diet_notes: "",
};
const emptyMetricForm = {
  entry_date: todayIso(),
  weight_lbs: "",
  ldl_mg_dl: "",
  hdl_mg_dl: "",
  total_cholesterol_mg_dl: "",
  triglycerides_mg_dl: "",
  blood_pressure_systolic: "",
  blood_pressure_diastolic: "",
  blood_glucose_mg_dl: "",
  // Backlog B18.1 (2026-08-18). The 2026 ACC/AHA dyslipidemia guideline
  // names ApoB and Lp(a) as measurements that change risk assessment, and
  // these are the numbers a household working on LDL actually gets handed.
  apob_mg_dl: "",
  lpa_value: "",
  lpa_unit: "",
  hba1c_percent: "",
  waist_cm: "",
  // The extra lab results (uric acid, ALT, ferritin...) -- see utils/healthFields.js.
  extras: {},
  fasting: "",
  notes: "",
};

export default function HealthPage({ initialTab = null } = {}) {
  // Only the setter is used -- the value is read through prefsForm below.
  const [, setPreferences] = useState(null);
  const [prefsForm, setPrefsForm] = useState(null);
  const [prefsSaving, setPrefsSaving] = useState(false);
  // Backlog B3.1/B3.2 -- the fixed allergen taxonomy + observance levels
  // the deterministic check runs against (app/services/allergen_service.py),
  // fetched once from GET /household/allergen-options rather than
  // hardcoded here so backend and frontend can never drift apart.
  const [allergenOptions, setAllergenOptions] = useState({ allergens: [], observance_levels: [] });
  // Backlog B2.3 -- same server-driven pattern as allergenOptions above,
  // fetched from GET /household/dietary-pattern-options rather than
  // hardcoded so the dropdown can't drift out of sync with
  // dietary_pattern_service.DIETARY_PATTERNS.
  const [patternOptions, setPatternOptions] = useState({ patterns: [] });

  const [members, setMembers] = useState([]);
  const [selectedMemberId, setSelectedMemberId] = useState(null);
  const [tab, setTab] = useState(() => {
    if (initialTab && HEALTH_TABS.some((t) => t.key === initialTab)) return initialTab;
    try {
      const saved = localStorage.getItem(HEALTH_TAB_STORAGE_KEY);
      return HEALTH_TABS.some((t) => t.key === saved) ? saved : "overview";
    } catch {
      return "overview";
    }
  });
  function selectTab(key) {
    setTab(key);
    try {
      localStorage.setItem(HEALTH_TAB_STORAGE_KEY, key);
    } catch {
      // Private mode: the tab just will not be remembered.
    }
  }
  const [showMemberForm, setShowMemberForm] = useState(false);
  const [memberForm, setMemberForm] = useState(emptyMemberForm);
  // null = the form is adding; an id = it is editing that member.
  const [editingMemberId, setEditingMemberId] = useState(null);

  const [metrics, setMetrics] = useState([]);
  const [trends, setTrends] = useState(null);
  const [metricForm, setMetricForm] = useState(emptyMetricForm);
  const [metricBusy, setMetricBusy] = useState(false);

  const [loading, setLoading] = useState(true);
  const [error, setError] = useState(null);

  // Backlog B8.1 -- bloodwork import (PDF/CSV/photo/pasted text) instead
  // of typing every field by hand. Same preview-then-confirm shape as
  // recipe import: the job returns extracted-but-unsaved rows, each
  // confirmed individually (or all at once) through the existing
  // POST /health/metrics endpoint below, so BMI computation/validation
  // stays on the one real code path.
  const [showBloodworkImport] = useState(true); // always open: it lives in its own Import tab
  const [bloodworkFile, setBloodworkFile] = useState(null);
  const [bloodworkText, setBloodworkText] = useState("");
  const bloodworkJob = useBackgroundJob("chef.job.bloodwork_import");
  const [bloodworkEnqueueError, setBloodworkEnqueueError] = useState(null);
  const [bloodworkPreview, setBloodworkPreview] = useState([]); // [{ _key, entry_date, weight_lbs, ldl_mg_dl, ..., member_id }]
  const [bloodworkConfirming, setBloodworkConfirming] = useState(false);
  // Who the report says it is for (name/DOB as printed) and which household
  // member that matches -- see lab_import_service.match_patient. Shown, never stored.
  const [bloodworkPatient, setBloodworkPatient] = useState(null);
  const [bloodworkNotice, setBloodworkNotice] = useState(null);
  const [overviewVersion, setOverviewVersion] = useState(0); // bump to refetch the results overview
  const bloodworkImporting = bloodworkJob.busy;

  // Backlog B8.2 -- wearable/health-platform import (weight + daily step
  // count), same preview-then-confirm shape as bloodwork import above,
  // confirming through the same POST /health/metrics endpoint. An Apple
  // Health export (.xml or the .zip the Health app produces) is parsed
  // deterministically server-side; any other file (a Health Connect
  // export, a Withings CSV, etc.) goes through the same AI-extraction
  // pipeline bloodwork import uses -- see health_service.py's module
  // comment for why Health Connect has no dedicated parser here.
  const [showWearableImport] = useState(true);
  const [wearableFile, setWearableFile] = useState(null);
  const wearableJob = useBackgroundJob("chef.job.wearable_import");
  const [wearableEnqueueError, setWearableEnqueueError] = useState(null);
  const [wearablePreview, setWearablePreview] = useState([]); // [{ _key, entry_date, weight_lbs, steps, member_id }]
  const [wearableConfirming, setWearableConfirming] = useState(false);
  const wearableImporting = wearableJob.busy;

  // True when the household data failed to load (network blip, server restarting).
  // The page must say so and offer a retry -- showing "no household members yet"
  // would be a false statement about the data, not a loading state.
  const [loadFailed, setLoadFailed] = useState(false);
  const [loadAttempts, setLoadAttempts] = useState(0);

  async function refresh() {
    setLoading(true);
    setError(null);
    try {
      const [prefs, memberList, allergenOpts, patternOpts] = await Promise.all([
        api.get("/household/preferences"),
        api.get("/household/members"),
        api.get("/household/allergen-options"),
        api.get("/household/dietary-pattern-options"),
      ]);
      setPreferences(prefs);
      setPrefsForm({
        household_size: prefs.household_size,
        dietary_restrictions: (prefs.dietary_restrictions || []).join(", "),
        goals: prefs.goals || "",
        indulgence_frequency: prefs.indulgence_frequency,
        max_prep_time_minutes: prefs.max_prep_time_minutes ?? "",
        notes: prefs.notes || "",
        restricted_allergens: prefs.restricted_allergens || [],
        gluten_observance_level: prefs.gluten_observance_level || "",
        dietary_pattern: prefs.dietary_pattern || "",
        pantry_staples: (prefs.pantry_staples || []).join(", "),
      });
      setAllergenOptions(allergenOpts);
      setPatternOptions(patternOpts);
      setMembers(memberList);
      if (memberList.length > 0 && selectedMemberId === null) {
        setSelectedMemberId(memberList[0].id);
      }
      setLoadFailed(false);
      setLoadAttempts(0);
    } catch (e) {
      setError(e.message);
      setLoadFailed(true);
      setLoadAttempts((n) => n + 1);
    } finally {
      setLoading(false);
    }
  }

  useEffect(() => {
    refresh();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  // A server that is restarting answers in a few seconds: retry quietly a few
  // times before leaving the failure on screen for the person to retry by hand.
  useEffect(() => {
    if (!loadFailed || loadAttempts >= 4) return undefined;
    const timer = setTimeout(refresh, 2500 * loadAttempts);
    return () => clearTimeout(timer);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [loadFailed, loadAttempts]);

  async function refreshMemberData(memberId) {
    if (!memberId) {
      setMetrics([]);
      setTrends(null);
      return;
    }
    const [metricList, trendData] = await Promise.all([
      api.get(`/health/metrics?household_member_id=${memberId}`),
      api.get(`/health/trends?household_member_id=${memberId}`).catch(() => null),
    ]);
    setMetrics(metricList);
    setTrends(trendData);
  }

  useEffect(() => {
    refreshMemberData(selectedMemberId);
     
  }, [selectedMemberId]);

  async function savePreferences(e) {
    e.preventDefault();
    setPrefsSaving(true);
    try {
      const updated = await api.patch("/household/preferences", {
        household_size: Number(prefsForm.household_size) || 2,
        dietary_restrictions: prefsForm.dietary_restrictions.split(",").map((s) => s.trim()).filter(Boolean),
        goals: prefsForm.goals || null,
        indulgence_frequency: prefsForm.indulgence_frequency,
        max_prep_time_minutes: prefsForm.max_prep_time_minutes ? Number(prefsForm.max_prep_time_minutes) : null,
        notes: prefsForm.notes || null,
        restricted_allergens: prefsForm.restricted_allergens,
        gluten_observance_level: prefsForm.restricted_allergens.includes("gluten")
          ? prefsForm.gluten_observance_level || "flexible"
          : null,
        dietary_pattern: prefsForm.dietary_pattern || null,
        pantry_staples: prefsForm.pantry_staples.split(",").map((s) => s.trim()).filter(Boolean),
      });
      setPreferences(updated);
      setPrefsForm((f) => ({
        ...f,
        restricted_allergens: updated.restricted_allergens || [],
        gluten_observance_level: updated.gluten_observance_level || "",
        dietary_pattern: updated.dietary_pattern || "",
        pantry_staples: (updated.pantry_staples || []).join(", "),
        max_prep_time_minutes: updated.max_prep_time_minutes ?? "",
      }));
    } catch (e) {
      setError(e.message);
    } finally {
      setPrefsSaving(false);
    }
  }

  function toggleAllergen(key) {
    setPrefsForm((f) => {
      const has = f.restricted_allergens.includes(key);
      return {
        ...f,
        restricted_allergens: has ? f.restricted_allergens.filter((a) => a !== key) : [...f.restricted_allergens, key],
      };
    });
  }

  /** One handler for add AND edit (2026-08-18, author-requested). The
   * backend has had PATCH /household/members/{id} since members existed;
   * there was simply no way to reach it from the UI, so a typo in a height
   * meant deleting the member and losing their metrics history with them. */
  async function handleSubmitMember(e) {
    e.preventDefault();
    const payload = {
      name: memberForm.name,
      birth_date: memberForm.birth_date || null,
      height_cm: memberForm.height_cm === "" ? null : Number(memberForm.height_cm),
      sex: memberForm.sex || null,
      activity_level: memberForm.activity_level || null,
      notes: memberForm.notes || null,
      // Per-person eating targets; blank = follow the household setting.
      dietary_pattern: memberForm.dietary_pattern || null,
      net_carb_limit_g: memberForm.net_carb_limit_g === "" ? null : Number(memberForm.net_carb_limit_g),
      diet_notes: memberForm.diet_notes || null,
    };
    const saved = editingMemberId
      ? await api.patch(`/household/members/${editingMemberId}`, payload)
      : await api.post("/household/members", payload);
    setMemberForm(emptyMemberForm);
    setEditingMemberId(null);
    setShowMemberForm(false);
    setMembers(await api.get("/household/members"));
    setSelectedMemberId(saved.id);
  }

  function startEditingMember(member) {
    setEditingMemberId(member.id);
    setMemberForm({
      name: member.name || "",
      // Already `YYYY-MM-DD` from the API, which is exactly what
      // <input type="date"> wants -- no parsing, no timezone to get wrong.
      birth_date: member.birth_date || "",
      height_cm: member.height_cm ?? "",
      sex: member.sex || "",
      activity_level: member.activity_level || "",
      notes: member.notes || "",
      dietary_pattern: member.dietary_pattern || "",
      net_carb_limit_g: member.net_carb_limit_g ?? "",
      diet_notes: member.diet_notes || "",
    });
    setShowMemberForm(true);
  }

  function cancelMemberForm() {
    setEditingMemberId(null);
    setMemberForm(emptyMemberForm);
    setShowMemberForm(false);
  }

  async function handleDeleteMember(memberId) {
    if (!window.confirm("Remove this household member and their logged metrics history?")) return;
    await api.del(`/household/members/${memberId}`);
    setSelectedMemberId(null);
    const memberList = await api.get("/household/members");
    setMembers(memberList);
    if (memberList.length > 0) setSelectedMemberId(memberList[0].id);
  }

  async function handleLogMetric(e) {
    e.preventDefault();
    if (!selectedMemberId) return;
    setMetricBusy(true);
    try {
      await api.post("/health/metrics", {
        household_member_id: selectedMemberId,
        entry_date: metricForm.entry_date,
        weight_kg: lbsToKg(metricForm.weight_lbs),
        ldl_mg_dl: metricForm.ldl_mg_dl === "" ? null : Number(metricForm.ldl_mg_dl),
        hdl_mg_dl: metricForm.hdl_mg_dl === "" ? null : Number(metricForm.hdl_mg_dl),
        total_cholesterol_mg_dl: metricForm.total_cholesterol_mg_dl === "" ? null : Number(metricForm.total_cholesterol_mg_dl),
        triglycerides_mg_dl: metricForm.triglycerides_mg_dl === "" ? null : Number(metricForm.triglycerides_mg_dl),
        blood_pressure_systolic: metricForm.blood_pressure_systolic === "" ? null : Number(metricForm.blood_pressure_systolic),
        blood_pressure_diastolic: metricForm.blood_pressure_diastolic === "" ? null : Number(metricForm.blood_pressure_diastolic),
        blood_glucose_mg_dl: metricForm.blood_glucose_mg_dl === "" ? null : Number(metricForm.blood_glucose_mg_dl),
        apob_mg_dl: metricForm.apob_mg_dl === "" ? null : Number(metricForm.apob_mg_dl),
        lpa_value: metricForm.lpa_value === "" ? null : Number(metricForm.lpa_value),
        // The unit rides with the value or neither is sent -- an Lp(a)
        // number whose scale is unknown is worse than no number.
        lpa_unit: metricForm.lpa_value === "" ? null : metricForm.lpa_unit || null,
        hba1c_percent: metricForm.hba1c_percent === "" ? null : Number(metricForm.hba1c_percent),
        waist_cm: metricForm.waist_cm === "" ? null : Number(metricForm.waist_cm),
        ...Object.fromEntries(
          EXTRA_LAB_FIELDS.map((f) => {
            const v = metricForm.extras?.[f.key];
            return [f.key, v === "" || v == null ? null : Number(v)];
          })
        ),
        fasting: metricForm.fasting === "" ? null : Number(metricForm.fasting),
        notes: metricForm.notes || null,
      });
      setMetricForm(emptyMetricForm);
      await refreshMemberData(selectedMemberId);
    } catch (e) {
      setError(e.message);
    } finally {
      setMetricBusy(false);
    }
  }

  async function handleDeleteMetric(entryId) {
    await api.del(`/health/metrics/${entryId}`);
    refreshMemberData(selectedMemberId);
  }

  // Backlog B8.1 -- bloodwork import handlers.
  useEffect(() => {
    if (!bloodworkJob.result) return;
    const entries = bloodworkJob.result.entries || [];
    const patient = bloodworkJob.result.patient || { status: "unknown" };
    setBloodworkPatient(patient);
    setBloodworkNotice(null);
    // A matched report pre-selects ITS member; a report that names someone
    // who is not a household member (or two people) leaves the choice blank
    // rather than silently filing it under whoever is selected on this page.
    const defaultMember =
      (patient.status === "match" || patient.status === "possible") && patient.member_id
        ? patient.member_id
        : ["mismatch", "conflict", "ambiguous"].includes(patient.status)
          ? ""
          : (selectedMemberId ?? "");
    setBloodworkPreview(
      entries.map((e, i) => ({
        _key: `${Date.now()}-${i}`,
        entry_date: e.entry_date || todayIso(),
        weight_lbs: e.weight_kg != null ? kgToLbs(e.weight_kg) : "",
        ldl_mg_dl: e.ldl_mg_dl ?? "",
        hdl_mg_dl: e.hdl_mg_dl ?? "",
        total_cholesterol_mg_dl: e.total_cholesterol_mg_dl ?? "",
        triglycerides_mg_dl: e.triglycerides_mg_dl ?? "",
        blood_pressure_systolic: e.blood_pressure_systolic ?? "",
        blood_pressure_diastolic: e.blood_pressure_diastolic ?? "",
        blood_glucose_mg_dl: e.blood_glucose_mg_dl ?? "",
        apob_mg_dl: e.apob_mg_dl ?? "",
        lpa_value: e.lpa_value ?? "",
        lpa_unit: e.lpa_unit ?? "",
        hba1c_percent: e.hba1c_percent ?? "",
        waist_cm: e.waist_cm ?? "",
        extras: Object.fromEntries(EXTRA_LAB_FIELDS.map((f) => [f.key, e[f.key] ?? ""])),
        fasting: e.fasting ?? null,
        warnings: e.warnings || [],
        provenance: e.provenance || {},
        member_id: defaultMember,
      }))
    );
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [bloodworkJob.result]);

  async function handleBloodworkSubmit(e) {
    e.preventDefault();
    setBloodworkEnqueueError(null);
    bloodworkJob.clear();
    setBloodworkPreview([]);
    if (!bloodworkFile && !bloodworkText.trim()) {
      setBloodworkEnqueueError("Upload a file (PDF/CSV/photo) or paste the values as text.");
      return;
    }
    try {
      const form = new FormData();
      if (bloodworkFile) form.append("file", bloodworkFile);
      if (bloodworkText.trim()) form.append("text", bloodworkText.trim());
      const enqueued = await api.post("/health/import", form);
      bloodworkJob.poll(enqueued.job_id);
    } catch (err) {
      setBloodworkEnqueueError(err.message);
    }
  }

  function updateBloodworkRow(key, field, value) {
    setBloodworkPreview((rows) => rows.map((r) => (r._key === key ? { ...r, [field]: value } : r)));
  }

  function discardBloodworkRow(key) {
    setBloodworkPreview((rows) => rows.filter((r) => r._key !== key));
  }

  // Returns true when the row is finished (saved, merged or already there).
  async function confirmBloodworkRow(row, { quiet = false } = {}) {
    if (!row.member_id) {
      setError("Choose a household member for this entry before confirming.");
      return false;
    }
    // Wrong-person guard: the report named someone, and the chosen member is not them.
    const p = bloodworkPatient;
    const chosen = members.find((m) => m.id === Number(row.member_id));
    const named = p?.found_name ? `${p.found_name}${p.found_dob ? ` (DOB ${p.found_dob})` : ""}` : null;
    if (!quiet && named && p.status !== "unknown" && !(p.member_id && Number(row.member_id) === p.member_id)) {
      const ok = window.confirm(
        `This report is for ${named}, which does not match ${chosen ? chosen.name : "the chosen member"}.\n\n` +
          "Save these results under that person anyway?"
      );
      if (!ok) return false;
    }
    setBloodworkConfirming(true);
    try {
      const num = (v) => (v === "" || v == null ? null : Number(v));
      const result = await api.post("/health/metrics/import-row", {
        household_member_id: Number(row.member_id),
        entry_date: row.entry_date,
        weight_kg: lbsToKg(row.weight_lbs),
        ldl_mg_dl: num(row.ldl_mg_dl),
        hdl_mg_dl: num(row.hdl_mg_dl),
        total_cholesterol_mg_dl: num(row.total_cholesterol_mg_dl),
        triglycerides_mg_dl: num(row.triglycerides_mg_dl),
        blood_pressure_systolic: num(row.blood_pressure_systolic),
        blood_pressure_diastolic: num(row.blood_pressure_diastolic),
        blood_glucose_mg_dl: num(row.blood_glucose_mg_dl),
        apob_mg_dl: num(row.apob_mg_dl),
        // Lp(a) travels with its unit or not at all (see the model): a
        // number whose scale is unknown must not join a trend line.
        lpa_value: row.lpa_value === "" || !row.lpa_unit ? null : Number(row.lpa_value),
        lpa_unit: row.lpa_value === "" || !row.lpa_unit ? null : row.lpa_unit,
        hba1c_percent: num(row.hba1c_percent),
        waist_cm: num(row.waist_cm),
        ...Object.fromEntries(Object.entries(row.extras || {}).map(([k, v]) => [k, num(v)])),
        fasting: row.fasting,
        source: "import",
      });
      const who = chosen ? chosen.name : "member";
      setBloodworkNotice(
        result.status === "duplicate"
          ? `Already saved for ${who} on ${row.entry_date} -- nothing added.`
          : result.status === "merged"
            ? `Added to ${who}'s existing ${row.entry_date} entry: ${result.added_fields.join(", ")}.`
            : `Saved a new ${row.entry_date} entry for ${who}.`
      );
      discardBloodworkRow(row._key);
      if (Number(row.member_id) === selectedMemberId) await refreshMemberData(selectedMemberId);
      setOverviewVersion((v) => v + 1);
      return true;
    } catch (err) {
      if (err.status === 409 && err.detail?.conflicts) {
        setError(
          `Not saved: ${err.detail.message}. ` +
            err.detail.conflicts.map((c) => `${c.field} is already ${c.existing} (this report says ${c.incoming})`).join("; ") +
            ". Edit or discard this row."
        );
      } else {
        setError(err.message);
      }
      return false;
    } finally {
      setBloodworkConfirming(false);
    }
  }

  async function confirmAllBloodworkRows() {
    const p = bloodworkPatient;
    const mismatched = bloodworkPreview.filter(
      (r) => p?.found_name && p.status !== "unknown" && !(p.member_id && Number(r.member_id) === p.member_id)
    );
    if (mismatched.length > 0) {
      const ok = window.confirm(
        `This report is for ${p.found_name}${p.found_dob ? ` (DOB ${p.found_dob})` : ""}, which does not match the ` +
          "member chosen on one or more rows.\n\nSave all rows under the chosen members anyway?"
      );
      if (!ok) return;
    }
    for (const row of bloodworkPreview) {
       
      // same reasoning as anywhere else in this app that posts several
      // rows in sequence: keeps error attribution to one row at a time
      // rather than racing several POSTs against the same member's log.
      await confirmBloodworkRow(row, { quiet: true });
    }
  }

  // Backlog B8.2 -- wearable import handlers, same shape as bloodwork's above.
  useEffect(() => {
    if (!wearableJob.result) return;
    const entries = wearableJob.result.entries || [];
    setWearablePreview(
      entries.map((e, i) => ({
        _key: `${Date.now()}-${i}`,
        entry_date: e.entry_date || todayIso(),
        weight_lbs: e.weight_kg != null ? kgToLbs(e.weight_kg) : "",
        steps: e.steps ?? "",
        member_id: selectedMemberId ?? "",
      }))
    );
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [wearableJob.result]);

  async function handleWearableSubmit(e) {
    e.preventDefault();
    setWearableEnqueueError(null);
    wearableJob.clear();
    setWearablePreview([]);
    if (!wearableFile) {
      setWearableEnqueueError("Upload an Apple Health export (.xml or .zip) or another export file.");
      return;
    }
    try {
      const form = new FormData();
      form.append("file", wearableFile);
      const enqueued = await api.post("/health/import-wearable", form);
      wearableJob.poll(enqueued.job_id);
    } catch (err) {
      setWearableEnqueueError(err.message);
    }
  }

  function updateWearableRow(key, field, value) {
    setWearablePreview((rows) => rows.map((r) => (r._key === key ? { ...r, [field]: value } : r)));
  }

  function discardWearableRow(key) {
    setWearablePreview((rows) => rows.filter((r) => r._key !== key));
  }

  async function confirmWearableRow(row) {
    if (!row.member_id) {
      setError("Choose a household member for this entry before confirming.");
      return;
    }
    setWearableConfirming(true);
    try {
      await api.post("/health/metrics", {
        household_member_id: Number(row.member_id),
        entry_date: row.entry_date,
        weight_kg: row.weight_lbs === "" ? null : lbsToKg(row.weight_lbs),
        steps: row.steps === "" ? null : Number(row.steps),
        source: "import",
      });
      discardWearableRow(row._key);
      if (Number(row.member_id) === selectedMemberId) await refreshMemberData(selectedMemberId);
    } catch (err) {
      setError(err.message);
    } finally {
      setWearableConfirming(false);
    }
  }

  async function confirmAllWearableRows() {
    for (const row of wearablePreview) {
       
      await confirmWearableRow(row);
    }
  }

  const selectedMember = members.find((m) => m.id === selectedMemberId) || null;

  /** Waist-to-height for the selected member (B18.3). Deliberately a ratio
   * and nothing else -- no band, no colour, no "your risk is". Interpreting
   * it is a clinician's job and this app has no standing to hand somebody a
   * risk label; the number and its trend are what a feedback loop needs.
   * Mirrors health_service.waist_to_height_ratio, which is the server-side
   * source of the same figure. */
  function waistToHeight(waistCm) {
    const height = selectedMember?.height_cm;
    if (!waistCm || !height) return null;
    return (Math.round((waistCm / height) * 1000) / 1000).toFixed(3);
  }

  return (
    <div>
      {error && <p className="error-text">{error}</p>}

      <div className="settings-tabbar" role="tablist" data-tour="health-tabs">
        {HEALTH_TABS.map((t) => (
          <button
            key={t.key}
            type="button"
            role="tab"
            aria-selected={tab === t.key}
            className={`settings-tab${tab === t.key ? " active" : ""}`}
            onClick={() => selectTab(t.key)}
          >
            {t.label}
          </button>
        ))}
      </div>

      {tab === "overview" && (
        <>
      <ResultsOverview refreshKey={overviewVersion} />

        </>
      )}

      {tab === "household" && loadFailed && (
        <div className="card">
          <h3>Household</h3>
          <p className="error-text">
            Could not load your household data{loadAttempts < 4 ? " -- retrying..." : ""}. Your members and
            preferences have not been lost; this page just could not reach the server.
          </p>
          <button type="button" className="btn btn-secondary" onClick={refresh} disabled={loading}>
            {loading ? "Retrying..." : "Retry now"}
          </button>
        </div>
      )}
      {tab === "household" && !loadFailed && (
        <>
      <div className="card">
        <h3>
          Household preferences
          <InfoTip label="Household preferences" wikiEntry="allergens-and-claims">
            Restrictions here are structured data checked by ordinary code, not by asking a model &mdash; a
            recipe containing something you exclude is flagged every time. Chef flags what it finds; it never
            certifies what it did not find.
          </InfoTip>
        </h3>
        {prefsForm && (
          <form onSubmit={savePreferences}>
            <div className="form-row">
              <label>
                Household size
                <input
                  type="number"
                  min="1"
                  value={prefsForm.household_size}
                  onChange={(e) => setPrefsForm((f) => ({ ...f, household_size: e.target.value }))}
                />
              </label>
              <label>
                Indulgence frequency
                <select
                  value={prefsForm.indulgence_frequency}
                  onChange={(e) => setPrefsForm((f) => ({ ...f, indulgence_frequency: e.target.value }))}
                >
                  <option value="daily">daily</option>
                  <option value="weekly">weekly</option>
                  <option value="biweekly">biweekly</option>
                  <option value="rarely">rarely</option>
                </select>
              </label>
              <label>
                Max prep+cook time (minutes)
                <input
                  type="number"
                  min="1"
                  placeholder="no limit"
                  value={prefsForm.max_prep_time_minutes}
                  onChange={(e) => setPrefsForm((f) => ({ ...f, max_prep_time_minutes: e.target.value }))}
                />
                <span className="hint">Steers weekly generation toward faster recipes. Leave blank for no limit.</span>
              </label>
            </div>
            <label className="field-block">
              Dietary restrictions
              <textarea
                rows={2}
                placeholder="gluten_free, celiac, low_sodium"
                value={prefsForm.dietary_restrictions}
                onChange={(e) => setPrefsForm((f) => ({ ...f, dietary_restrictions: e.target.value }))}
              />
              <span className="hint">
                Comma-separated, free text. Given to the AI as context. For restrictions you want checked
                deterministically against every recipe, tick them under <strong>Allergens &amp; restrictions</strong>{" "}
                below instead &mdash; that check is code, not a model.
              </span>
            </label>
            <label className="field-block">
              Goals
              <textarea
                rows={4}
                placeholder={"e.g. Reduce LDL cholesterol. Quick weeknight prep, 30 minutes or less.\nLeftovers welcome. Both of us are about 20lb over ideal weight."}
                value={prefsForm.goals}
                onChange={(e) => setPrefsForm((f) => ({ ...f, goals: e.target.value }))}
              />
              <span className="hint">
                Plain sentences, as you would say them to a dietitian. This goes into every meal-plan prompt, so
                specifics ("30 minutes or less", "no seafood on weeknights") steer it far better than one word.
              </span>
            </label>
            <label className="field-block">
              Pantry staples &mdash; always on hand, never on the grocery list
              <textarea
                rows={2}
                placeholder="salt, pepper, olive oil, flour, sugar"
                value={prefsForm.pantry_staples}
                onChange={(e) => setPrefsForm((f) => ({ ...f, pantry_staples: e.target.value }))}
              />
              <span className="hint">
                Matched ingredients are left off the grocery list entirely, regardless of quantity or what's
                currently tracked in inventory.
              </span>
            </label>
            <label className="field-block">
              Dietary pattern
              <select
                value={prefsForm.dietary_pattern}
                onChange={(e) => setPrefsForm((f) => ({ ...f, dietary_pattern: e.target.value }))}
              >
                <option value="">None -- use Goals above as free text</option>
                {patternOptions.patterns.map((p) => (
                  <option key={p.key} value={p.key}>
                    {p.label}
                  </option>
                ))}
              </select>
              {prefsForm.dietary_pattern && (
                <span className="hint">
                  {patternOptions.patterns.find((p) => p.key === prefsForm.dietary_pattern)?.description}
                </span>
              )}
            </label>

            <fieldset>
              <legend>Allergens &amp; restrictions to check for</legend>
              <p className="hint">
                Checked items are matched against every recipe's ingredients automatically -- at import, in the
                weekly meal-plan preview, and again before a meal is confirmed as made.
              </p>
              <div className="form-row">
                {allergenOptions.allergens.map((a) => (
                  <label className="checkbox-label inline" key={a.key}>
                    <input
                      type="checkbox"
                      checked={prefsForm.restricted_allergens.includes(a.key)}
                      onChange={() => toggleAllergen(a.key)}
                    />
                    {a.label}
                  </label>
                ))}
              </div>
              {prefsForm.restricted_allergens.includes("gluten") && (
                <label>
                  Gluten observance level
                  <select
                    value={prefsForm.gluten_observance_level}
                    onChange={(e) => setPrefsForm((f) => ({ ...f, gluten_observance_level: e.target.value }))}
                  >
                    {allergenOptions.observance_levels.map((o) => (
                      <option key={o.key} value={o.key}>
                        {o.label}
                      </option>
                    ))}
                  </select>
                  <span className="hint">
                    "No cross-contact" also flags non-certified oats and similar ingredients that commonly share
                    equipment with wheat, even though oats aren't gluten-containing themselves.
                  </span>
                </label>
              )}
            </fieldset>

            <div className="form-actions">
              <button className="btn btn-primary" type="submit" disabled={prefsSaving}>
                {prefsSaving ? "Saving..." : "Save preferences"}
              </button>
            </div>
          </form>
        )}
      </div>

      <div className="card">
        <div className="page-toolbar">
          <h3 className="u-no-margin">Household members</h3>
          <button className="btn btn-secondary btn-sm" onClick={() => setShowMemberForm((v) => !v)}>
            {showMemberForm ? "Close" : "+ Add member"}
          </button>
        </div>

        {showMemberForm && (
          <form className="item-form" onSubmit={handleSubmitMember}>
            <div className="form-row">
              <label>
                Name
                <input required value={memberForm.name} onChange={(e) => setMemberForm((f) => ({ ...f, name: e.target.value }))} />
              </label>
              <label>
                Birth date
                <input
                  type="date"
                  value={memberForm.birth_date}
                  max={todayIso()}
                  onChange={(e) => setMemberForm((f) => ({ ...f, birth_date: e.target.value }))}
                />
              </label>
              <label>
                Height (cm)
                <input
                  type="number"
                  min="0"
                  value={memberForm.height_cm}
                  onChange={(e) => setMemberForm((f) => ({ ...f, height_cm: e.target.value }))}
                />
              </label>
            </div>
            <div className="form-row">
              <label>
                Sex
                <select value={memberForm.sex} onChange={(e) => setMemberForm((f) => ({ ...f, sex: e.target.value }))}>
                  <option value="">unspecified</option>
                  <option value="male">male</option>
                  <option value="female">female</option>
                  <option value="other">other</option>
                </select>
              </label>
              <label>
                Activity level
                <select
                  value={memberForm.activity_level}
                  onChange={(e) => setMemberForm((f) => ({ ...f, activity_level: e.target.value }))}
                >
                  <option value="">unspecified</option>
                  <option value="sedentary">sedentary</option>
                  <option value="light">light</option>
                  <option value="moderate">moderate</option>
                  <option value="active">active</option>
                </select>
              </label>
            </div>
            <fieldset className="member-diet-fieldset">
              <legend>
                Eating targets (optional)
                <InfoTip label="Eating targets" wikiEntry="member-targets">
                  Use these when someone in the household eats differently from the rest -- strict low-carb, say.
                  The planner shares one main meal where it can and adds small per-person adjustments where it
                  cannot. Leave blank to follow the household setting.
                </InfoTip>
              </legend>
              <div className="form-row">
                <label>
                  Eating pattern
                  <select
                    value={memberForm.dietary_pattern}
                    onChange={(e) => setMemberForm((f) => ({ ...f, dietary_pattern: e.target.value }))}
                  >
                    <option value="">follow the household setting</option>
                    {patternOptions.patterns.map((p) => (
                      <option key={p.key} value={p.key}>
                        {p.label}
                      </option>
                    ))}
                  </select>
                </label>
                <label>
                  Daily net-carb limit (g)
                  <input
                    type="number"
                    min="0"
                    max="500"
                    step="any"
                    placeholder="none"
                    value={memberForm.net_carb_limit_g}
                    onChange={(e) => setMemberForm((f) => ({ ...f, net_carb_limit_g: e.target.value }))}
                  />
                </label>
              </div>
              <label>
                What this person eats differently
                <textarea
                  rows={2}
                  placeholder="e.g. keeps apples, honey and sweetened yogurt; no dairy at night"
                  value={memberForm.diet_notes}
                  onChange={(e) => setMemberForm((f) => ({ ...f, diet_notes: e.target.value }))}
                />
              </label>
            </fieldset>
            <div className="form-actions">
              <button className="btn btn-primary" type="submit">
                {editingMemberId ? "Save changes" : "Add member"}
              </button>
              <button className="btn btn-secondary" type="button" onClick={cancelMemberForm}>
                Cancel
              </button>
            </div>
          </form>
        )}

        {loading ? (
          <p>Loading...</p>
        ) : members.length === 0 ? (
          <p>No household members yet. Add one to start tracking body metrics.</p>
        ) : (
          <ul className="member-list">
            {members.map((m) => (
              <li key={m.id} className={m.id === selectedMemberId ? "member-item selected" : "member-item"}>
                <button className="btn-link" onClick={() => setSelectedMemberId(m.id)}>
                  {m.name}
                </button>
                <span className="hint">
                  {m.age != null ? `${m.age}y` : ""} {m.height_cm ? `${m.height_cm}cm` : ""}{" "}
                  {m.activity_level || ""}
                  {!m.birth_date && m.age != null && " (age entered directly -- edit to add a birth date)"}
                  {(m.dietary_pattern || m.net_carb_limit_g != null) && (
                    <span className="tag">
                      {[
                        patternOptions.patterns.find((p) => p.key === m.dietary_pattern)?.label,
                        m.net_carb_limit_g != null ? `<${m.net_carb_limit_g} g net carbs/day` : null,
                      ]
                        .filter(Boolean)
                        .join(" · ")}
                    </span>
                  )}
                </span>
                <button className="btn-link" onClick={() => startEditingMember(m)}>
                  Edit
                </button>
                <button className="btn-link btn-link-danger" onClick={() => handleDeleteMember(m.id)}>
                  Remove
                </button>
              </li>
            ))}
          </ul>
        )}
      </div>

        </>
      )}

      {tab === "metrics" && (
        <>
          {!selectedMember && (
            <div className="card">
              <p className="hint">
                {loadFailed
                  ? "Household data could not be loaded yet -- see the Household tab to retry."
                  : "Add a household member first (Household tab) to log and chart their results."}
              </p>
            </div>
          )}
      {members.length > 1 && (
        <label className="health-member-picker">
          Showing
          <select value={selectedMemberId ?? ""} onChange={(e) => setSelectedMemberId(Number(e.target.value))}>
            {members.map((m) => (
              <option key={m.id} value={m.id}>
                {m.name}
              </option>
            ))}
          </select>
        </label>
      )}
      {selectedMember && (
        <div className="card">
          <h3>{selectedMember.name}'s health metrics</h3>
          {!selectedMember.height_cm && (
            <p className="hint">Add a height for this member above to enable automatic BMI calculation.</p>
          )}

          {trends && (
            <div className="trend-chart-grid">
              <TrendChart
                label="Weight"
                unit=" lbs"
                points={metrics.map((m) => ({ date: m.entry_date, value: m.weight_kg != null ? kgToLbs(m.weight_kg) : null }))}
              />
              <TrendChart
                label="LDL cholesterol"
                unit=" mg/dL"
                points={metrics.map((m) => ({ date: m.entry_date, value: m.ldl_mg_dl }))}
              />
            </div>
          )}

          <form className="item-form" onSubmit={handleLogMetric}>
            <div className="form-row">
              <label>
                Date
                <input
                  type="date"
                  value={metricForm.entry_date}
                  onChange={(e) => setMetricForm((f) => ({ ...f, entry_date: e.target.value }))}
                  required
                />
              </label>
              <label>
                Weight (lbs)
                <input
                  type="number"
                  step="any"
                  value={metricForm.weight_lbs}
                  onChange={(e) => setMetricForm((f) => ({ ...f, weight_lbs: e.target.value }))}
                />
              </label>
            </div>
            <div className="form-row">
              <label>
                LDL (mg/dL)
                <input type="number" value={metricForm.ldl_mg_dl} onChange={(e) => setMetricForm((f) => ({ ...f, ldl_mg_dl: e.target.value }))} />
              </label>
              <label>
                HDL (mg/dL)
                <input type="number" value={metricForm.hdl_mg_dl} onChange={(e) => setMetricForm((f) => ({ ...f, hdl_mg_dl: e.target.value }))} />
              </label>
              <label>
                Total cholesterol (mg/dL)
                <input
                  type="number"
                  value={metricForm.total_cholesterol_mg_dl}
                  onChange={(e) => setMetricForm((f) => ({ ...f, total_cholesterol_mg_dl: e.target.value }))}
                />
              </label>
              <label>
                Triglycerides (mg/dL)
                <input
                  type="number"
                  value={metricForm.triglycerides_mg_dl}
                  onChange={(e) => setMetricForm((f) => ({ ...f, triglycerides_mg_dl: e.target.value }))}
                />
              </label>
            </div>
            <div className="form-row">
              <label>
                Blood pressure systolic
                <input
                  type="number"
                  value={metricForm.blood_pressure_systolic}
                  onChange={(e) => setMetricForm((f) => ({ ...f, blood_pressure_systolic: e.target.value }))}
                />
              </label>
              <label>
                Blood pressure diastolic
                <input
                  type="number"
                  value={metricForm.blood_pressure_diastolic}
                  onChange={(e) => setMetricForm((f) => ({ ...f, blood_pressure_diastolic: e.target.value }))}
                />
              </label>
              <label>
                Glucose (mg/dL)
                <input
                  type="number"
                  value={metricForm.blood_glucose_mg_dl}
                  onChange={(e) => setMetricForm((f) => ({ ...f, blood_glucose_mg_dl: e.target.value }))}
                />
              </label>
            </div>
            <div className="form-row">
              <label>
                ApoB (mg/dL)
                <InfoTip label="ApoB" wikiEntry="biomarkers">
                  Apolipoprotein B counts the atherogenic particles themselves rather than the cholesterol they
                  carry. The 2026 ACC/AHA guideline treats it as a measurement that can change risk assessment
                  when it disagrees with LDL-C.
                </InfoTip>
                <input
                  type="number"
                  step="any"
                  value={metricForm.apob_mg_dl}
                  onChange={(e) => setMetricForm((f) => ({ ...f, apob_mg_dl: e.target.value }))}
                />
              </label>
              <label>
                Lp(a)
                <InfoTip label="Lp(a)" wikiEntry="biomarkers">
                  Lipoprotein(a) is largely genetic and stable for life, so one measurement is usually enough.
                  It is reported in two units that are <strong>not</strong> reliably interconvertible &mdash;
                  enter the number and the unit your lab printed, and Chef will not convert between them.
                </InfoTip>
                <input
                  type="number"
                  step="any"
                  value={metricForm.lpa_value}
                  onChange={(e) => setMetricForm((f) => ({ ...f, lpa_value: e.target.value }))}
                />
              </label>
              <label>
                Lp(a) unit
                <select
                  value={metricForm.lpa_unit}
                  // Required only once there is a number to attach it to.
                  required={metricForm.lpa_value !== ""}
                  onChange={(e) => setMetricForm((f) => ({ ...f, lpa_unit: e.target.value }))}
                >
                  <option value="">-- pick one --</option>
                  <option value="mg_dl">mg/dL</option>
                  <option value="nmol_l">nmol/L</option>
                </select>
              </label>
              <label>
                HbA1c (%)
                <input
                  type="number"
                  step="any"
                  value={metricForm.hba1c_percent}
                  onChange={(e) => setMetricForm((f) => ({ ...f, hba1c_percent: e.target.value }))}
                />
              </label>
              <label>
                Waist (cm)
                <InfoTip label="Waist circumference" wikiEntry="biomarkers">
                  Shown beside BMI, never instead of it. BMI cannot tell where mass sits, and the 2025 Lancet
                  Commission on clinical obesity moved diagnosis toward BMI <em>plus</em> a measure like this
                  one. Chef shows the waist-to-height ratio and its trend, and deliberately attaches no risk
                  label to it.
                </InfoTip>
                <input
                  type="number"
                  step="any"
                  value={metricForm.waist_cm}
                  onChange={(e) => setMetricForm((f) => ({ ...f, waist_cm: e.target.value }))}
                />
              </label>
            </div>
            <details className="more-results">
              <summary>More results (optional): uric acid, liver, kidney, vitamins, thyroid...</summary>
              <p className="hint">
                Units are fixed per field. Anything outside its typical adult range is passed to the meal planner;
                leave a field blank if you do not have that result.
              </p>
              <div className="bloodwork-grid">
                {EXTRA_LAB_FIELDS.map((f) => (
                  <label className="bloodwork-field" key={f.key}>
                    {f.label} ({f.unit})
                    <input
                      type="number"
                      step="any"
                      value={metricForm.extras?.[f.key] ?? ""}
                      onChange={(e) =>
                        setMetricForm((m) => ({ ...m, extras: { ...(m.extras || {}), [f.key]: e.target.value } }))
                      }
                    />
                  </label>
                ))}
                <label className="bloodwork-field">
                  Sample
                  <select
                    value={metricForm.fasting}
                    onChange={(e) => setMetricForm((m) => ({ ...m, fasting: e.target.value }))}
                  >
                    <option value="">unknown</option>
                    <option value="1">fasting</option>
                    <option value="0">not fasting</option>
                  </select>
                </label>
              </div>
            </details>
            <div className="form-actions">
              <button className="btn btn-primary" type="submit" disabled={metricBusy}>
                {metricBusy ? "Saving..." : "Log entry"}
              </button>
            </div>
          </form>

          {metrics.length > 0 && (
            <table className="data-table">
              <thead>
                <tr>
                  <th>Date</th>
                  <th>Weight</th>
                  <th>Steps</th>
                  <th>BMI</th>
                  <th>LDL / HDL</th>
                  <th>ApoB</th>
                  <th>Lp(a)</th>
                  <th>HbA1c</th>
                  <th>Waist</th>
                  <th>BP</th>
                  <th></th>
                </tr>
              </thead>
              <tbody>
                {metrics.map((m) => (
                  <tr key={m.id}>
                    <td>{formatDate(m.entry_date)}</td>
                    <td>{m.weight_kg != null ? `${kgToLbs(m.weight_kg)} lbs` : "—"}</td>
                    <td>{m.steps != null ? m.steps.toLocaleString() : "—"}</td>
                    <td>{m.bmi ?? "—"}</td>
                    <td>
                      {m.ldl_mg_dl ?? "—"} / {m.hdl_mg_dl ?? "—"}
                    </td>
                    <td>{m.apob_mg_dl ?? "—"}</td>
                    <td>
                      {/* The unit is shown WITH the value, always. mg/dL and
                          nmol/L are not reliably interconvertible, so a bare
                          number here would be ambiguous by roughly 2.5x. */}
                      {m.lpa_value != null
                        ? `${m.lpa_value} ${m.lpa_unit === "nmol_l" ? "nmol/L" : "mg/dL"}`
                        : "—"}
                    </td>
                    <td>{m.hba1c_percent != null ? `${m.hba1c_percent}%` : "—"}</td>
                    <td>
                      {m.waist_cm != null ? `${m.waist_cm}cm` : "—"}
                      {waistToHeight(m.waist_cm) && (
                        <div className="hint">W/H {waistToHeight(m.waist_cm)}</div>
                      )}
                    </td>
                    <td>
                      {m.blood_pressure_systolic && m.blood_pressure_diastolic
                        ? `${m.blood_pressure_systolic}/${m.blood_pressure_diastolic}`
                        : "—"}
                    </td>
                    <td>
                      <button className="btn-link btn-link-danger" onClick={() => handleDeleteMetric(m.id)}>
                        Delete
                      </button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </div>
      )}

        </>
      )}

      {tab === "import" && (
        <>
      <div className="card">
        <h3>Import results</h3>
        <p className="hint">
          Bring in lab reports and health-app exports. Every import is a preview you review before anything is saved.
        </p>
          {showBloodworkImport && (
            <div className="bloodwork-import">
              <p className="hint">
                Upload a lab report (PDF or a photo of a printed report), a CSV/text export, or paste values
                directly -- extracted numbers are a preview to review before anything is saved. Numbers
                are read by ordinary code wherever the report is a readable table (no AI involved), and unit
                conversion (lbs, mmol/L) is exact arithmetic. The AI is used only for layouts the code cannot
                read and for photos or scanned PDFs -- those rows are flagged, so compare them with the
                original before confirming.
              </p>
              <form onSubmit={handleBloodworkSubmit}>
                <div className="form-row">
                  <label>
                    File (PDF, CSV, or photo)
                    <input
                      type="file"
                      accept=".pdf,.csv,.txt,image/*"
                      onChange={(e) => setBloodworkFile(e.target.files?.[0] || null)}
                    />
                  </label>
                </div>
                <label>
                  Or paste values as text
                  <textarea
                    rows={2}
                    placeholder="e.g. LDL 130, HDL 45, Total 210, Triglycerides 150, dated 7/15/2026"
                    value={bloodworkText}
                    onChange={(e) => setBloodworkText(e.target.value)}
                  />
                </label>
                <div className="form-actions">
                  <button className="btn btn-secondary" type="submit" disabled={bloodworkImporting}>
                    {bloodworkImporting && <span className="busy-spinner" aria-hidden="true" />}
                    {bloodworkJob.status === "queued" ? "Queued..." : bloodworkImporting ? "Reading..." : "Extract"}
                  </button>
                </div>
                {(bloodworkEnqueueError || bloodworkJob.error) && (
                  <p className="error-text">{bloodworkEnqueueError || bloodworkJob.error}</p>
                )}
              </form>

              {bloodworkNotice && <p className="hint">{bloodworkNotice}</p>}
              {bloodworkPreview.length > 0 && bloodworkPatient && (
                <PatientBanner patient={bloodworkPatient} members={members} />
              )}
              {bloodworkPreview.length > 0 && (
                <>
                  <div className="bloodwork-cards">
                    {bloodworkPreview.map((row) => {
                      const set = (key, value) => updateBloodworkRow(row._key, key, value);
                      const num = (label, key, step = "any") => (
                        <label className="bloodwork-field" key={key}>
                          {label}
                          <input type="number" step={step} value={row[key]} onChange={(e) => set(key, e.target.value)} />
                        </label>
                      );
                      const shownExtras = EXTRA_LAB_FIELDS.filter((f) => row.extras?.[f.key] !== "" && row.extras?.[f.key] != null);
                      return (
                        <div className="bloodwork-card" key={row._key}>
                          <div className="bloodwork-card-head">
                            <label className="bloodwork-field">
                              Member
                              <select value={row.member_id} onChange={(e) => set("member_id", e.target.value)}>
                                <option value="">-- choose --</option>
                                {members.map((m) => (
                                  <option key={m.id} value={m.id}>
                                    {m.name}
                                  </option>
                                ))}
                              </select>
                            </label>
                            <label className="bloodwork-field">
                              Date
                              <input type="date" value={row.entry_date} onChange={(e) => set("entry_date", e.target.value)} />
                            </label>
                            {row.fasting === 0 && <span className="bloodwork-tag">Non-fasting</span>}
                            {row.fasting === 1 && <span className="bloodwork-tag">Fasting</span>}
                          </div>
                          <div className="bloodwork-grid">
                            {num("Weight (lbs)", "weight_lbs")}
                            {num("LDL (mg/dL)", "ldl_mg_dl")}
                            {num("HDL (mg/dL)", "hdl_mg_dl")}
                            {num("Total chol. (mg/dL)", "total_cholesterol_mg_dl")}
                            {num("Triglycerides (mg/dL)", "triglycerides_mg_dl")}
                            {num("Glucose (mg/dL)", "blood_glucose_mg_dl")}
                            {num("ApoB (mg/dL)", "apob_mg_dl")}
                            {num("HbA1c (%)", "hba1c_percent")}
                            {num("Waist (cm)", "waist_cm")}
                            <div className="bloodwork-field">
                              Blood pressure
                              <span className="bloodwork-bp">
                                <input
                                  type="number"
                                  placeholder="sys"
                                  aria-label="Systolic"
                                  value={row.blood_pressure_systolic}
                                  onChange={(e) => set("blood_pressure_systolic", e.target.value)}
                                />
                                /
                                <input
                                  type="number"
                                  placeholder="dia"
                                  aria-label="Diastolic"
                                  value={row.blood_pressure_diastolic}
                                  onChange={(e) => set("blood_pressure_diastolic", e.target.value)}
                                />
                              </span>
                            </div>
                            <div className="bloodwork-field">
                              Lp(a)
                              <span className="bloodwork-bp">
                                <input
                                  type="number"
                                  step="any"
                                  aria-label="Lp(a) value"
                                  value={row.lpa_value}
                                  onChange={(e) => set("lpa_value", e.target.value)}
                                />
                                <select
                                  value={row.lpa_unit}
                                  aria-label="Lp(a) unit"
                                  onChange={(e) => set("lpa_unit", e.target.value)}
                                >
                                  <option value="">unit?</option>
                                  <option value="mg_dl">mg/dL</option>
                                  <option value="nmol_l">nmol/L</option>
                                </select>
                              </span>
                            </div>
                            {shownExtras.map((f) => (
                              <label className="bloodwork-field" key={f.key}>
                                {f.label} ({f.unit})
                                <input
                                  type="number"
                                  step="any"
                                  value={row.extras[f.key]}
                                  onChange={(e) =>
                                    setBloodworkPreview((rows) =>
                                      rows.map((r) =>
                                        r._key === row._key ? { ...r, extras: { ...r.extras, [f.key]: e.target.value } } : r
                                      )
                                    )
                                  }
                                />
                              </label>
                            ))}
                          </div>
                          {Object.keys(row.provenance).length > 0 && (
                            <div className="bloodwork-prov-list">
                              {Object.entries(row.provenance).map(([field, pv]) => (
                                <span key={field} className="bloodwork-prov">
                                  {pv.label} {pv.raw_value}
                                  {pv.unit ? ` ${pv.unit}` : ""}
                                  {pv.converted ? " (converted)" : ""}
                                  {pv.flag ? ` [${pv.flag}]` : ""}
                                  {pv.verified === false ? " ⚠ not in text" : ""}
                                  {pv.verified === null ? " 📷 from photo" : ""}
                                </span>
                              ))}
                            </div>
                          )}
                          {row.warnings.map((w) => (
                            <p key={w} className="hint bloodwork-warning">
                              ⚠ {w}
                            </p>
                          ))}
                          <div className="form-actions">
                            <button
                              type="button"
                              className="btn btn-primary btn-sm"
                              disabled={bloodworkConfirming}
                              onClick={() => confirmBloodworkRow(row)}
                            >
                              Add
                            </button>
                            <button
                              type="button"
                              className="btn-link btn-link-danger"
                              disabled={bloodworkConfirming}
                              onClick={() => discardBloodworkRow(row._key)}
                            >
                              Discard
                            </button>
                          </div>
                        </div>
                      );
                    })}
                  </div>
                  {bloodworkJob.result?.method && (
                    <p className="hint">
                      Read by:{" "}
                      {{
                        text: "ordinary code (no AI)",
                        "text+ai": "ordinary code, with the AI filling gaps",
                        ai: "the AI (layout not recognised) -- values were checked against the text",
                        ai_image: "the AI, from a photo",
                        ai_scanned_pdf: "the AI, from a scanned PDF",
                      }[bloodworkJob.result.method] || bloodworkJob.result.method}
                      .
                    </p>
                  )}
                  <div className="form-actions">
                    <button
                      type="button"
                      className="btn btn-primary btn-sm"
                      disabled={bloodworkConfirming}
                      onClick={confirmAllBloodworkRows}
                    >
                      {bloodworkConfirming ? "Adding..." : "Add all to log"}
                    </button>
                  </div>
                </>
              )}
            </div>
          )}

          {showWearableImport && (
            <div className="bloodwork-import">
              <p className="hint">
                Upload an Apple Health export (Health app -&gt; profile picture -&gt; Export All Health Data --
                either the <code>.zip</code> it produces or the <code>export.xml</code> inside it) for weight and
                step counts, parsed directly with no AI step. Any other export (a Health Connect file, a
                Withings CSV, etc.) is read by the same AI extraction bloodwork import above uses -- Android
                Health Connect has no documented, stable export format to parse deterministically against, so a
                third-party Health Connect export tool's CSV/text output is the more reliable path there.
              </p>
              <form onSubmit={handleWearableSubmit}>
                <div className="form-row">
                  <label>
                    File (Apple Health .xml/.zip, or another export)
                    <input
                      type="file"
                      accept=".xml,.zip,.csv,.txt,.json"
                      onChange={(e) => setWearableFile(e.target.files?.[0] || null)}
                    />
                  </label>
                </div>
                <div className="form-actions">
                  <button className="btn btn-secondary" type="submit" disabled={wearableImporting}>
                    {wearableImporting && <span className="busy-spinner" aria-hidden="true" />}
                    {wearableJob.status === "queued" ? "Queued..." : wearableImporting ? "Reading..." : "Extract"}
                  </button>
                </div>
                {(wearableEnqueueError || wearableJob.error) && (
                  <p className="error-text">{wearableEnqueueError || wearableJob.error}</p>
                )}
              </form>

              {wearablePreview.length > 0 && (
                <>
                  <p className="hint">{wearablePreview.length} day(s) found -- review before adding to the log.</p>
                  <table className="data-table">
                    <thead>
                      <tr>
                        <th>Member</th>
                        <th>Date</th>
                        <th>Weight (lbs)</th>
                        <th>Steps</th>
                        <th></th>
                      </tr>
                    </thead>
                    <tbody>
                      {wearablePreview.map((row) => (
                        <tr key={row._key}>
                          <td data-label="Member">
                            <select
                              value={row.member_id}
                              onChange={(e) => updateWearableRow(row._key, "member_id", e.target.value)}
                            >
                              <option value="">-- choose --</option>
                              {members.map((m) => (
                                <option key={m.id} value={m.id}>
                                  {m.name}
                                </option>
                              ))}
                            </select>
                          </td>
                          <td data-label="Date">
                            <input
                              type="date"
                              value={row.entry_date}
                              onChange={(e) => updateWearableRow(row._key, "entry_date", e.target.value)}
                            />
                          </td>
                          <td data-label="Weight (lbs)">
                            <input
                              type="number"
                              step="any"
                              value={row.weight_lbs}
                              onChange={(e) => updateWearableRow(row._key, "weight_lbs", e.target.value)}
                            />
                          </td>
                          <td data-label="Steps">
                            <input
                              type="number"
                              value={row.steps}
                              onChange={(e) => updateWearableRow(row._key, "steps", e.target.value)}
                            />
                          </td>
                          <td>
                            <button
                              type="button"
                              className="btn-link"
                              disabled={wearableConfirming}
                              onClick={() => confirmWearableRow(row)}
                            >
                              Add
                            </button>
                            <button
                              type="button"
                              className="btn-link btn-link-danger"
                              disabled={wearableConfirming}
                              onClick={() => discardWearableRow(row._key)}
                            >
                              Discard
                            </button>
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                  <div className="form-actions">
                    <button
                      type="button"
                      className="btn btn-primary btn-sm"
                      disabled={wearableConfirming}
                      onClick={confirmAllWearableRows}
                    >
                      {wearableConfirming ? "Adding..." : "Add all to log"}
                    </button>
                  </div>
                </>
              )}
            </div>
          )}

      </div>
        </>
      )}

      {tab === "knowledge" && (
        <>
      <KnowledgeFilesPanel />

        </>
      )}
    </div>
  );
}


function PatientBanner({ patient, members }) {
  const who = patient.found_name
    ? `${patient.found_name}${patient.found_dob ? ` (DOB ${patient.found_dob})` : ""}`
    : null;
  const matched = members.find((m) => m.id === patient.member_id);
  let cls = "hint";
  let text;
  if (patient.status === "match") {
    text = `This report is for ${who}, which matches ${matched?.name ?? "a household member"} (name and date of birth).`;
  } else if (patient.status === "possible") {
    text = `This report is for ${who}. Only part of that matches ${matched?.name ?? "a household member"} -- check the member below.`;
  } else if (patient.status === "unknown") {
    text = "This report does not print a patient name or date of birth, so Chef cannot check who it belongs to. Choose the member yourself.";
  } else {
    cls = "error-text";
    text =
      patient.status === "conflict"
        ? `This report is for ${who}: the name fits one household member and the date of birth another. Choose the member carefully.`
        : patient.status === "ambiguous"
          ? `This report is for ${who}, which fits more than one household member. Choose the member carefully.`
          : `This report is for ${who}, who does not match any household member. Do not save it under someone else.`;
  }
  return <p className={cls}>{text}</p>;
}
