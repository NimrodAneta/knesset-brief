"""Split a Knesset committee protocol (DOCX) into speaker turns using its << tag >> markers."""
import re, sys, json
import docx

TAG = re.compile(r"<<\s*(\w+)\s*>>")


def turns(path):
    paras = [p.text for p in docx.Document(path).paragraphs]
    out, cur = [], None
    for i, t in enumerate(paras):
        m = TAG.findall(t)
        if m and m[0] in ("יור", "דובר", "אורח", "דובר_המשך", "מנהל", "קריאה"):
            name = TAG.sub("", t).strip().rstrip(":").strip()
            if m[0] == "דובר_המשך" and cur:
                continue
            cur = {"speaker": name, "kind": m[0], "para": i, "text": []}
            out.append(cur)
        elif cur is not None and t.strip():
            cur["text"].append(TAG.sub("", t).strip())
    for c in out:
        c["text"] = "\n".join(c["text"])
    return out


if __name__ == "__main__":
    json.dump(turns(sys.argv[1]), sys.stdout, ensure_ascii=False, indent=1)
