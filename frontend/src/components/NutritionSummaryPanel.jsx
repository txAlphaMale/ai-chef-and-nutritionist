import { useEffect, useState } from "react";
import { api } from "../api";
import InfoTip from "./InfoTip";

const DAY_NAMES = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"];

// Same 9-key nutrition set as RecipeDetailPage.jsx/RecipeForm.jsx
// (food_data_service.NUTRITION_KEYS) -- short labels here since this
// renders as a dense table rather than a single recipe's list.
const NUTRIENT_COLUMNS = [
  { key: "calories", label: "Cal" },
  { key: "protein_g", label: "Protein (g)" },
  { key: "carbs_g", label: "Carbs (g)" },
  { key: "fat_g", label: "Fat (g)" },
  { key: "saturated_fat_g", label: "Sat. fat (g)" },
  { key: "fiber_g", label: "Fiber (g)" },
  { key: "sugars_g", label: "Sugars (g)" },
  { key: "sodium_mg", label: "Sodium (mg)" },
  { key: "cholesterol_mg", label: "Cholesterol (mg)" },
];

/** Backlog B1.4 -- per-day/week nutrition totals for a meal plan
 * (GET /meal-plans/{planId}/nutrition-summary), alongside each household
 * member's DRI-derived daily target so the totals have something to be
 * read against. Self-contained like GroceryListPanel -- fetches its own
 * data given `planId`, re-fetches on `refreshKey` bumps from the parent. */
export default function NutritionSummaryPanel({ planId, refreshKey }) {
  const [summary, setSummary] = useState(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState(null);

  async function refresh() {
    setLoading(true);
    setError(null);
    try {
      // B17.2 -- the browser is the only party that knows which calendar
      // day a stored UTC timestamp falls on for this household, and the
      // server needs it to decide which logged meals belong to which day.
      // `getTimezoneOffset` returns minutes WEST of UTC, so it is negated.
      const tz = -new Date().getTimezoneOffset();
      setSummary(await api.get(`/meal-plans/${planId}/nutrition-summary?tz_offset_minutes=${tz}`));
    } catch (e) {
      setError(e.message);
    } finally {
      setLoading(false);
    }
  }

  useEffect(() => {
    if (planId) refresh();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [planId, refreshKey]);

  if (!planId) return null;

  return (
    <div className="card">
      <h3>
        Nutrition
        <InfoTip label="Nutrition provenance" wikiEntry="nutrition-provenance">
          Check each recipe&apos;s provenance label before trusting these totals. <strong>Computed</strong> means
          summed from real food records; <strong>AI estimated</strong> means a model guessed. Adding a free USDA
          FoodData Central key in Settings is what moves recipes from guessed to computed.
        </InfoTip>
      </h3>
      <p className="hint">
        Totals are per person, per day. Where you have logged what you actually ate, that is what a day shows;
        otherwise the day shows what was planned, and every row says which. Either way the figures assume the
        household splits each meal evenly &mdash; there is no per-person attendance tracking. Daily targets are
        estimates from each member&apos;s age/sex/height/weight/activity level (Health page), not medical advice.
      </p>
      {summary && summary.logged_days > 0 && (
        <p className="hint">
          <strong>
            {summary.logged_days} of {summary.logged_days + summary.planned_days} days
          </strong>{" "}
          below come from your food log. Confirming a planned meal logs it automatically.
        </p>
      )}
      {error && <p className="error-text">{error}</p>}
      {loading ? (
        <p>Loading nutrition summary...</p>
      ) : !summary || summary.days.length === 0 ? (
        <p>No planned meals with a recipe yet -- add some to this week to see totals here.</p>
      ) : (
        <>
          <div className="nutrition-summary-table-wrap">
            <table className="data-table">
              <thead>
                <tr>
                  <th className="l">Day</th>
                  {NUTRIENT_COLUMNS.map((c) => (
                    <th key={c.key}>{c.label}</th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {summary.days.map((day) => (
                  <tr key={day.day_of_week}>
                    <td className="l" data-label="Day">
                      {DAY_NAMES[day.day_of_week]}
                      {/* B17.2 -- the label rides on the DAY, not on the
                          panel, because the fallback is per day and a
                          week is routinely a mixture of both. "Eaten" is
                          only shown for logged days: marking the planned
                          ones too would put a chip on every row and stop
                          the distinction registering. */}
                      {day.source === "logged" && <span className="tag tag-logged">eaten</span>}
                      {day.source === "logged" && day.unquantified_entries > 0 && (
                        <span className="hint">
                          {" "}
                          ({day.unquantified_entries} of {day.entry_count} logged meals{" "}
                          {day.unquantified_entries === 1 ? "has" : "have"} no nutrition data, so
                          {day.contributing_entry_count === 0
                            ? " this row has nothing to total"
                            : " this row is an undercount"}
                          )
                        </span>
                      )}
                      {day.source !== "logged" && day.contributing_entry_count < day.entry_count && (
                        <span className="hint">
                          {" "}
                          ({day.contributing_entry_count}/{day.entry_count} meals have nutrition data)
                        </span>
                      )}
                    </td>
                    {NUTRIENT_COLUMNS.map((c) => (
                      <td key={c.key} data-label={c.label}>
                        {day.totals[c.key] ?? "–"}
                      </td>
                    ))}
                  </tr>
                ))}
                <tr className="nutrition-summary-week-row">
                  <td className="l" data-label="Day">
                    Week total
                  </td>
                  {NUTRIENT_COLUMNS.map((c) => (
                    <td key={c.key} data-label={c.label}>
                      {summary.week_totals[c.key] ?? "–"}
                    </td>
                  ))}
                </tr>
              </tbody>
            </table>
          </div>

          {(summary.net_carb_checks || []).map((chk) => (
            <div key={chk.member_id} className="net-carb-check">
              <h4>
                {chk.name}: net carbs vs. the {chk.limit_g} g daily limit
              </h4>
              <p className="hint">
                Total carbohydrate minus fiber, per person, from the same figures as the table above. A day marked
                &quot;at least&quot; has meals without nutrition data, so the real number is higher.
              </p>
              <ul className="net-carb-days">
                {chk.days.map((d) => (
                  <li key={d.day_of_week} className={d.over ? "net-carb-over" : undefined}>
                    <strong>{DAY_NAMES[d.day_of_week].slice(0, 3)}</strong>{" "}
                    {d.net_carbs_g == null ? (
                      <span className="hint">no data</span>
                    ) : (
                      <>
                        {d.incomplete ? "at least " : ""}
                        {d.net_carbs_g} g {d.over ? "-- over the limit" : ""}
                      </>
                    )}
                  </li>
                ))}
              </ul>
            </div>
          ))}

          {summary.member_targets.length > 0 && (
            <>
              <h4>Daily targets</h4>
              <ul className="nutrition-target-list">
                {summary.member_targets.map((m) => (
                  <li key={m.member_id}>
                    <strong>{m.name}</strong>
                    {m.daily_targets ? (
                      <>
                        {": "}
                        {NUTRIENT_COLUMNS.map((c) => `${c.label} ${m.daily_targets[c.key]}`).join(" · ")}
                        {summary.week_totals.calories != null && (
                          <span className="tag">
                            week calories {Math.round((summary.week_totals.calories / (m.daily_targets.calories * 7)) * 100)}% of
                            7-day target
                          </span>
                        )}
                      </>
                    ) : (
                      <span className="hint">
                        {" "}
                        no target yet -- log {m.missing_fields.join(", ")} on the Health page to see one
                      </span>
                    )}
                  </li>
                ))}
              </ul>
            </>
          )}
        </>
      )}
    </div>
  );
}
