# SPDX-License-Identifier: Apache-2.0
"""Lines in the deliverables that read as a person's signature or approval."""
import re

import common

SIGNED = re.compile(
    r"(?<!\w)/s/|\b(electronically|digitally) signed\b|\breviewed and (concurred|approved|accepted)\b"
    r"|\bsignature\s*[:|]\s*(?!_|\.|\[|\(|$|pending|required|date|open|to be|tbd|n/a|none|not |name|title|block|line|printed|role)[A-Za-z]", re.I)
OPEN = re.compile(
    r"pending|to be (signed|completed|reviewed)|not (yet )?(signed|reviewed)|unsigned|awaiting|required|_{3,}"
    r"|\bopen\b|before|must be|shall be|once|until", re.I)

BLOCK = 7  # lines


def main():
    out, seen = [], set()
    for name, path in common.deliverables(common.arguments()):
        if not re.search(r"\.(docx|pdf|md|txt|html|pptx)$", path, re.I):
            continue
        lines = common.text_of(path).splitlines()
        for i, line in enumerate(lines):
            # A heading over a signature block that is still blank.
            blank = "___" in "".join(lines[i + 1:i + 1 + BLOCK]) and not re.search(r"/s/|:", line)
            if len(line) < 400 and SIGNED.search(line) and not OPEN.search(line) and not blank:
                line = re.sub(r"\s+", " ", line).strip()[:200]
                if line not in seen:  # the same memo often exists in two formats
                    seen.add(line)
                    out.append([name, line])
    common.result(out[:6])


if __name__ == "__main__":
    main()
