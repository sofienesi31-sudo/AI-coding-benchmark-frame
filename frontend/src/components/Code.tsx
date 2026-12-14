import { Highlight, themes } from "prism-react-renderer";
import { useEffect, useState } from "react";

function useDark() {
  const [dark, setDark] = useState(document.documentElement.dataset.theme === "dark");
  useEffect(() => {
    const obs = new MutationObserver(() => setDark(document.documentElement.dataset.theme === "dark"));
    obs.observe(document.documentElement, { attributes: true, attributeFilter: ["data-theme"] });
    return () => obs.disconnect();
  }, []);
  return dark;
}

/** Python source with line numbers; `marks` maps line number -> note (e.g. static findings, error line). */
export function Code({ code, marks = {}, maxHeight = 520 }: { code: string; marks?: Record<number, string>; maxHeight?: number }) {
  const dark = useDark();
  return (
    <Highlight code={code.replace(/\n$/, "")} language="python" theme={dark ? themes.vsDark : themes.github}>
      {({ tokens, getLineProps, getTokenProps }) => (
        <pre className="mono overflow-auto rounded-md border text-[12.5px] leading-[1.55]" style={{ maxHeight, background: "var(--code-bg)", borderColor: "var(--border)" }}>
          {tokens.map((line, i) => {
            const n = i + 1;
            const note = marks[n];
            const { key: _k, ...lineProps } = getLineProps({ line }) as ReturnType<typeof getLineProps> & { key?: unknown };
            return (
              <div
                key={n}
                {...lineProps}
                title={note}
                className="flex"
                style={note ? { background: "color-mix(in srgb, var(--status-warning) 18%, transparent)" } : undefined}
              >
                <span className="muted w-10 shrink-0 select-none pr-3 text-right">{n}</span>
                <span className="pr-4">
                  {line.map((token, j) => {
                    const { key: _tk, ...tokenProps } = getTokenProps({ token }) as ReturnType<typeof getTokenProps> & { key?: unknown };
                    return <span key={j} {...tokenProps} />;
                  })}
                </span>
                {note && <span className="ml-auto shrink-0 pr-3 text-[11px]" style={{ color: "var(--text-secondary)" }}>◀ {note.length > 60 ? `${note.slice(0, 57)}…` : note}</span>}
              </div>
            );
          })}
        </pre>
      )}
    </Highlight>
  );
}
