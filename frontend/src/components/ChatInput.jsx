export default function ChatInput({ value, onChange, onSubmit, disabled }) {
  function handleSubmit(e) {
    e.preventDefault();
    if (!disabled && value.trim()) onSubmit();
  }

  return (
    <form className="chat-input" onSubmit={handleSubmit}>
      <input
        type="text"
        value={value}
        onChange={(e) => onChange(e.target.value)}
        placeholder="Ask a question about the HR database..."
        disabled={disabled}
      />
      <button type="submit" disabled={disabled || !value.trim()}>
        {disabled ? "Thinking..." : "Ask"}
      </button>
    </form>
  );
}
