// columns/rows, mirroring ask.py's _table() -- same data, rendered as HTML.
export default function ResultsTable({ result }) {
  if (!result || !result.rows.length) return null;
  const { columns, rows, truncated } = result;
  return (
    <div className="results">
      <div className="results-count">
        {rows.length} row{rows.length !== 1 ? "s" : ""}
        {truncated ? " (truncated)" : ""}
      </div>
      <table>
        <thead>
          <tr>
            {columns.map((c) => (
              <th key={c}>{c}</th>
            ))}
          </tr>
        </thead>
        <tbody>
          {rows.map((row, i) => (
            <tr key={i}>
              {row.map((v, j) => (
                <td key={j}>{v === null ? "" : String(v)}</td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
