const TOKEN = /(\[[^[\]\s]+_\d+\])/;

/** 遮罩後的文字：把 [手機號碼_1] 這類標記標出來，讓人一眼看出哪些內容被遮掉。 */
export function Masked({ text }: { text: string }) {
  return (
    <>
      {text.split(TOKEN).map((part, i) =>
        i % 2 === 1 ? <mark key={i} className="pii-token">{part}</mark> : part,
      )}
    </>
  );
}
