// The one-sentence explanation, or the give_up note when there isn't one.
export default function AnswerBlock({ explanation, answerNote }) {
  if (explanation) return <p className="answer">{explanation}</p>;
  if (answerNote) return <p className="answer answer-note">{answerNote}</p>;
  return null;
}
