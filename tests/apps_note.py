"""The apps line appears only for a task that has apps, and can be turned off."""
import ast, os, pathlib, types
src = (pathlib.Path(__file__).parent.parent / "harness.py").read_text()
keep = [n for n in ast.parse(src).body
        if (isinstance(n, ast.Assign) and n.targets[0].id in ("NOTE", "APPS"))
        or (isinstance(n, ast.FunctionDef) and n.name == "note")]
ns = {"os": os, "taskbridge": types.SimpleNamespace(Session=object)}
exec(compile(ast.Module(keep, []), "harness.py", "exec"), ns)
def make(*names):
  return ns["note"](types.SimpleNamespace(workdir="/app", mcp_servers=[{"name": n} for n in names]))
os.environ.pop("PLE_APPS", None)
plain = ns["NOTE"].format(workdir="/app")
assert make() == plain
assert make("office", "crm").startswith(plain) and "office, crm" in make("office", "crm")
os.environ["PLE_APPS"] = "off"
assert make("office") == plain
print("PASS apps note")
