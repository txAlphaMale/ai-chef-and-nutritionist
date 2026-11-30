import { useEffect, useState } from "react";
import { api } from "../api";
import { formatDate } from "../utils/datetime";

const STATUS_LABEL = { high: "high", low: "low" };

/** Every tracked metric (rows) by household member (columns): the latest
 * value, the date of the entry it came from, and a flag when it is outside
 * the typical lab range. A metric nobody has a result for shows "N/A" so a
 * gap in the household's data is visible. Ranges are the commonly printed
 * adult intervals, not a diagnosis (see WIKI: results overview). */
export default function ResultsOverview({ refreshKey }) {
  const [data, setData] = useState(null);
  const [error, setError] = useState(null);

  useEffect(() => {
    let alive = true;
    api
      .get("/health/overview")
      .then((d) => alive && setData(d))
      .catch((e) => alive && setError(e.message));
    return () => {
      alive = false;
    };
  }, [refreshKey]);

  if (error) return <div className="card"><p className="error-text">{error}</p></div>;
  if (!data) return null;
  if (data.members.length === 0) return null;

  return (
    <div className="card" data-tour="health-overview">
      <h3>Results overview</h3>
      <p className="hint">
        Latest result for each test, by person, with the date it came from. <strong>N/A</strong> means nothing has been
        imported or entered for that test yet. Highlighted values are outside the typical adult lab range (your
        lab&apos;s own printed range can differ) and are passed to the meal planner.
      </p>
      <div className="table-scroll">
        <table className="data-table results-overview">
          <thead>
            <tr>
              <th>Test</th>
              {data.members.map((m) => (
                <th key={m.id}>{m.name}</th>
              ))}
            </tr>
          </thead>
          <tbody>
            {data.rows.flatMap((row, i) => {
              const out = [];
              if (row.group !== data.rows[i - 1]?.group) {
                out.push(
                  <tr key={`g-${row.group}`} className="results-group-row">
                    <th colSpan={data.members.length + 1}>{row.group}</th>
                  </tr>
                );
              }
              out.push(
                <tr key={row.key}>
                  <td data-label="Test">
                    {row.label} <span className="hint">({row.unit})</span>
                  </td>
                  {data.members.map((m) => {
                    const c = row.cells[String(m.id)] || {};
                    const has = c.value != null || c.display != null;
                    return (
                      <td
                        key={m.id}
                        data-label={m.name}
                        className={c.status && STATUS_LABEL[c.status] ? `result-${c.status}` : undefined}
                      >
                        {has ? (
                          <>
                            <strong>{c.display ?? c.value}</strong>
                            {c.unit && c.display == null ? ` ${c.unit}` : ""}
                            {c.status && STATUS_LABEL[c.status] ? ` (${STATUS_LABEL[c.status]})` : ""}
                            <br />
                            <span className="hint">
                              {c.date ? formatDate(c.date) : ""}
                              {c.range ? ` · typical ${c.range}` : ""}
                            </span>
                          </>
                        ) : (
                          <span className="hint">N/A</span>
                        )}
                      </td>
                    );
                  })}
                </tr>
              );
              return out;
            })}
          </tbody>
        </table>
      </div>
    </div>
  );
}
