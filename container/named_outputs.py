# SPDX-License-Identifier: Apache-2.0
"""Which files does the task ask for, besides those in an output folder?

A file name counts when the nearest verb before it is about writing, not about
reading, and no such file exists when the run starts. `paths` came with a
folder. `bare` names came without one, so any folder will do for them, and so
will the inside of a submission zip. `brief` is the text of the files that hold the
task itself.
"""
import os
import re
import time

import common

WRITE = re.compile(
    r"\b(sav(?:e|ed|ing)|writ(?:e|es|ing|ten)|creat\w*|produc\w*|deliver\w*|submi\w*|outputs?|plac(?:e|ed)|put|prepar\w*"
    r"|export\w*|generat\w*|draft\w*|named?|call(?:ed)? it|return\w*|contain\w*|includ\w*)\b", re.I)
READ = re.compile(
    r"\b(read(?:s|ing)?|see|us(?:e|es|ing)|from|per|follow(?:s|ing)?|defin\w*|describ\w*|provided|given|supplied"
    r"|against|according|based on|import\w*|call(?:s|ing)?|fill in|copy of|compar\w*|review\w*|open(?:s|ing)?)\b(?! files?\b| deliverables?\b)", re.I)
FILE = re.compile(
    r"(?<![\w./:*-])((?:\./|/)?(?:[\w.-]+/)*[\w-][\w.-]*\.(?:zip|xlsx|csv|tsv|json|docx|pptx|dxf|pdf|md|txt|html|ifc|py|svg|png|step|inp))(?![\w/])", re.I)
# Shapes to fill in or to look at, not files to hand in.
PATTERN = re.compile(r"template|example|schema|sample|(^|/)(task|brief|readme)\.md$", re.I)
BRIEF = 40_000  # characters
WINDOW = 250  # characters before the name in which the verb must stand


def nearest_is_writing(before):
    write = max((m.start() for m in WRITE.finditer(before)), default=-1)
    read = max((m.start() for m in READ.finditer(before)), default=-1)
    return write > read


def main():
    args = common.arguments()
    workdir, text = args["workdir"], args["task"]
    stated = re.search(r"working in `([^`]+)`", text, re.I)
    base = stated.group(1) if stated else workdir
    have, brief = set(), []
    named = [os.path.normpath(os.path.join(base, n)) for n in re.findall(r"[\w./-]+\.(?:md|txt)\b", text)]
    for root, files in common.walk(workdir, 8):
        have.update(f.lower() for f in files)
        near = root == workdir or os.path.relpath(root, workdir).count("/") <= 1
        for f in files:
            path = os.path.join(root, f)
            is_task = near and f.lower() in ("task.md", "brief.md")
            if is_task or path in named or near and f.lower() == "readme.md":
                with open(path, errors="ignore") as copy:
                    brief.append(copy.read(BRIEF))
                if is_task:
                    text += "\n\n" + brief[-1]
    paths, bare = [], []
    for m in FILE.finditer(text):
        name = m.group(1)
        if (PATTERN.search(name) or os.path.basename(name).lower() in have
                or not nearest_is_writing(text[max(0, m.start() - WINDOW):m.start()])):
            continue
        if "/" in name:
            full = os.path.normpath(os.path.join(base, name))
            if full.startswith("/tmp/") and not common.under(full, workdir) or os.path.exists(full):
                continue
            if full not in paths:
                paths.append(full)
        elif name not in bare:
            bare.append(name)
    bare = [b for b in bare if not any(os.path.basename(p) == b for p in paths)]
    common.result({"paths": paths[:12], "bare": bare[:12], "brief": "\n".join(brief)[:BRIEF], "now": time.time()})


if __name__ == "__main__":
    main()
