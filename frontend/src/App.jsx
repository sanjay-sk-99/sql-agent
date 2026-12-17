import { useState } from "react";
import { streamChat, resetSession } from "./api.js";
import ChatInput from "./components/ChatInput.jsx";
import TraceView from "./components/TraceView.jsx";
import AnswerBlock from "./components/AnswerBlock.jsx";
import ResultsTable from "./components/ResultsTable.jsx";

function getSessionId() {
  let id = sessionStorage.getItem("sql-agent-session-id");
  if (!id) {
    id = crypto.randomUUID();
    sessionStorage.setItem("sql-agent-session-id", id);
  }
  return id;
}

export default function App() {
  const [sessionId, setSessionId] = useState(getSessionId);
  const [provider, setProvider] = useState("gemini");
  const [question, setQuestion] = useState("");
  const [turns, setTurns] = useState([]);
  const [inFlight, setInFlight] = useState(null); // {question, steps}

  async function ask() {
    const q = question;
    setQuestion("");
    setInFlight({ question: q, steps: [] });

    await streamChat(sessionId, q, provider, (event) => {
      if (event.type === "trace") {
        setInFlight((prev) => ({ ...prev, steps: [...prev.steps, event] }));
      } else if (event.type === "done") {
        setTurns((prev) => [
          ...prev,
          {
            question: q,
            sql: event.sql,
            explanation: event.explanation,
            answerNote: event.answer_note,
            attempts: event.attempts,
            result: event.result,
          },
        ]);
        setInFlight(null);
      }
    });
  }

  async function newConversation() {
    await resetSession(sessionId);
    sessionStorage.removeItem("sql-agent-session-id");
    setSessionId(getSessionId());
    setTurns([]);
  }

  return (
    <div className="app">
      <header>
        <h1>SQL Agent</h1>
        <select value={provider} onChange={(e) => setProvider(e.target.value)}>
          <option value="gemini">gemini</option>
          <option value="ollama">ollama</option>
        </select>
        <button onClick={newConversation}>New conversation</button>
      </header>

      <main>
        {turns.map((t, i) => (
          <section key={i} className="turn">
            <p className="question">{t.question}</p>
            <AnswerBlock explanation={t.explanation} answerNote={t.answerNote} />
            {t.sql && <pre className="sql">{t.sql}</pre>}
            <ResultsTable result={t.result} />
          </section>
        ))}

        {inFlight && (
          <section className="turn turn-pending">
            <p className="question">{inFlight.question}</p>
            <TraceView steps={inFlight.steps} />
          </section>
        )}
      </main>

      <ChatInput
        value={question}
        onChange={setQuestion}
        onSubmit={ask}
        disabled={inFlight !== null}
      />
    </div>
  );
}
