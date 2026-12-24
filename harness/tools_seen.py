"""The tools in one request, by name, for either program."""
def tools_seen(body):
    out = []
    def walk(ts, pre=""):
        for t in ts or []:
            if t.get("type") == "namespace": walk(t.get("tools"), pre + t["name"] + "/")
            else: out.append(pre + (t.get("name") or t.get("type", "?")))
    walk(body.get("tools"))
    for x in body.get("input") or []:
        if x.get("type") == "additional_tools": walk(x.get("tools"))
    return out
