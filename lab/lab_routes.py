"""Only loopback listeners in the disposable lab network namespace."""
import os


def port(role, route=None):
    layout = os.environ.get("RFF_LAYOUT", "single")
    if layout == "single":
        if route is not None or "RFF_" + role in os.environ:
            raise ValueError("custom route outside cluster")
        return 9000
    if layout != "D1":
        raise ValueError("unknown lab layout")
    default = {"MOUNT": "proxy", "WRITER": "B", "READ": "C"}[role]
    if route is None:
        route = os.environ.get("RFF_" + role, default)
    return {"A": 9101, "B": 9102, "C": 9103, "D": 9104, "proxy": 9105}[route]


def endpoint(role, route=None):
    return f"http://127.0.0.1:{port(role, route)}"
