"""The "Tiger Steps" window: the full steps of a manual answer, on the side or main screen.

Started by Tiger as its own process (python tiger.py --steps <file>) so it never holds up
listening. The file says what to show and where:
{"question", "items": [{title, heading, intro, text, steps, url, source}], "monitor": {x, y, w, h},
 "where": "side"|"main", "close_after_s": 180}
"""
import json
import sys
import textwrap

TITLE = "Tiger Steps"


def geometry(mon, where):
    """Window size and place: the whole side screen, or the right third of the main one
    (so the course stays visible)."""
    if not mon:
        return 760, 900, None, None
    if where == "side":
        return mon["w"], mon["h"], mon["x"], mon["y"]
    w = max(520, mon["w"] // 3)
    h = int(mon["h"] * 0.86)
    return w, h, mon["x"] + mon["w"] - w - 24, mon["y"] + int(mon["h"] * 0.07)


def render_lines(data):
    """[(style, text)] in reading order; styles: title, heading, text, step, source."""
    q = (data.get("question") or "").strip().rstrip("?")
    q = " ".join("I" if w == "i" else w for w in q.split())
    out = [("title", q[:1].upper() + q[1:] + "?")] if q else []
    for it in data.get("items") or []:
        head = it.get("title", "") + (f" - {it['heading']}" if it.get("heading") else "")
        out.append(("heading", head))
        if it.get("intro"):
            out.append(("text", it["intro"]))
        if it.get("text"):
            out.append(("text", it["text"]))
        for n, s in enumerate(it.get("steps") or [], 1):
            out.append(("step", f"{n}.  {s}"))
        src = it.get("source", "")
        if it.get("url"):
            src += f"  ·  {it['url']}"
        if src:
            out.append(("source", src))
    return out


def main(path):
    import tkinter as tk
    with open(path, encoding="utf-8") as f:
        data = json.load(f)
    mon, where = data.get("monitor"), data.get("where", "main")
    w, h, x, y = geometry(mon, where)
    scale = max(1.0, (mon or {}).get("h", 1080) / 1080)
    size = int((22 if where == "side" else 17) * scale)

    root = tk.Tk()
    root.title(TITLE)
    root.configure(bg="#10161c")
    root.geometry(f"{w}x{h}" + (f"+{x}+{y}" if x is not None else ""))
    if where == "side":
        root.overrideredirect(True)                  # the whole side screen, no frame
    root.attributes("-topmost", True)

    bar = tk.Frame(root, bg="#10161c")
    bar.pack(fill="x", padx=int(24 * scale), pady=(int(16 * scale), 0))
    tk.Label(bar, text="Tiger  ·  say \"Tiger, close the steps\"", fg="#7f8c99", bg="#10161c",
             font=("Segoe UI", int(size * 0.7))).pack(side="left")
    tk.Button(bar, text="Close", command=root.destroy, font=("Segoe UI", int(size * 0.7)),
              relief="flat", bg="#26313b", fg="white", activebackground="#33414e").pack(side="right")

    txt = tk.Text(root, wrap="word", bg="#10161c", fg="#e8edf2", relief="flat", bd=0,
                  padx=int(28 * scale), pady=int(12 * scale), font=("Segoe UI", size),
                  spacing1=int(4 * scale), spacing3=int(6 * scale), cursor="arrow")
    txt.pack(fill="both", expand=True)
    txt.tag_configure("title", font=("Segoe UI Semibold", int(size * 1.35)), foreground="#ffffff",
                      spacing3=int(14 * scale))
    txt.tag_configure("heading", font=("Segoe UI Semibold", int(size * 1.05)), foreground="#8fd18f",
                      spacing1=int(18 * scale))
    txt.tag_configure("step", lmargin1=int(10 * scale), lmargin2=int(42 * scale))
    txt.tag_configure("source", font=("Segoe UI", int(size * 0.62)), foreground="#7f8c99",
                      spacing3=int(10 * scale))
    for style, line in render_lines(data):
        txt.insert("end", line + "\n", style)
    txt.configure(state="disabled")

    root.bind("<Escape>", lambda e: root.destroy())
    secs = int(data.get("close_after_s") or 0)
    if secs > 0:
        root.after(secs * 1000, root.destroy)
    root.mainloop()


def as_text(data, width=80):
    """Plain text of the window, for --type mode and tests."""
    out = []
    for style, line in render_lines(data):
        out.append(textwrap.fill(line, width, subsequent_indent="    " if style == "step" else ""))
    return "\n".join(out)


if __name__ == "__main__":
    main(sys.argv[1])
