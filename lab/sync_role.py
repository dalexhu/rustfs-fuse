"""Discard fd paths in the sidecar. Retain only fixed RustFS role names."""
import re


def classify(line, detail=False):
    match = re.search(r"\(\d+<([^>]+)>",line)
    if not match:
        return "unknown"
    path=match[1].removesuffix(" (deleted)")
    name=path.rsplit("/",1)[-1]
    if name.startswith("part."):
        return "part"
    if name.startswith("xl.meta"):
        if detail:
            if "/.rustfs.sys/tmp/" in path or "/.minio.sys/tmp/" in path:
                return "meta_tmp"
            if "/probe/" in path:
                return "meta_object"
            return "meta_other"
        return "meta"
    if "/.rustfs.sys/tmp/" in path or "/.minio.sys/tmp/" in path:
        return "tmp"
    if name=="probe":
        return "object"
    return "other"
