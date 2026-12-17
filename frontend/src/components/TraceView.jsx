// Live step list for the in-flight turn -- the same trace lines ask.py
// prints, just appearing one at a time as the agent actually runs them.
export default function TraceView({ steps }) {
  if (!steps.length) return null;
  return (
    <ul className="trace">
      {steps.map((s, i) => (
        <li key={i} className={/VIOLATION|REJECTED/.test(s.detail) ? "trace-bad" : ""}>
          <span className="trace-step">{s.step}</span>
          <span className="trace-detail">{s.detail}</span>
        </li>
      ))}
    </ul>
  );
}
