#!/usr/bin/env bash
# Offline cases for .github/run_task.sh with stand-ins for docker, uv and sudo.
set -u
HERE=$(cd "$(dirname "$0")/.." && pwd); fails=0
case_() { # name, lookup failures before success, grades that fail, expected text, expected calls
  T=$(mktemp -d); mkdir -p "$T/bin" "$T/kit"; echo "$2" >"$T/dns"; echo "$3" >"$T/bad"; : >"$T/calls"
  cat >"$T/bin/docker" <<X
#!/bin/bash
[ "\$1" = pull ] && [ "\$(cat $T/dns)" = 1000 ] && exit 1
[ "\$1" = run ] || exit 0
n=\$(cat $T/dns); [ "\$n" -gt 0 ] && { echo \$((n-1)) >$T/dns; exit 1; }; exit 0
X
  cat >"$T/bin/uv" <<X
#!/bin/bash
case "\$*" in *--regrade*) echo regrade >>$T/calls;; *) echo "run \$*" >>$T/calls;; esac
n=\$(cat $T/bad); k=ok; [ "\$n" -gt 0 ] && { k="grader failed"; echo \$((n-1)) >$T/bad; }
mkdir -p runs/a; echo "{\"tasks\":[{\"id\":\"t1\",\"kind\":\"\$k\"}]}" >runs/a/results.json
X
  printf '#!/bin/bash\nexit 0\n' >"$T/bin/sudo"; chmod +x "$T"/bin/*
  out=$(cd "$T/kit" && PATH="$T/bin:$PATH" RUNNER_TEMP=$T GITHUB_WORKSPACE=$T PLE_PROBE_PAUSE=0 JUDGE_BASE_URL=https://judge.example/v1 bash "$HERE/.github/run_task.sh" t1 30 0.95 2>&1; echo "rc=$?")
  calls=$(sed 's/ .*--attempts/ attempts/' "$T/calls" | tr '\n' ',')
  if [[ "$out" == *"$4"* && "$calls" == "$5" ]]; then echo "PASS $1"; else echo "FAIL $1: [$calls] $out"; fails=1; fi
  rm -rf "$T"
}
case_ "normal run is graded once" 0 0 "rc=0" "run attempts 1,"
case_ "a lookup fault that clears after a restart" 2 0 "ok (try 3)" "run attempts 1,"
case_ "no lookup at all: nothing starts" 99 0 "nothing was started or spent" ""
case_ "failed grading is repeated without the agent" 0 1 "regrade exit code: 0" "run attempts 1,regrade,"
case_ "grading fails again: files kept, one repeat only" 0 9 "still no grade" "run attempts 1,regrade,"
case_ "the test image cannot be fetched: the run still goes ahead" 1000 0 "was not checked" "run attempts 1,"
exit $fails
