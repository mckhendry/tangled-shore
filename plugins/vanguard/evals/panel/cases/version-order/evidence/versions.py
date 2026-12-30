def key(version: str):
    number, _, pre = version.partition("-")
    return [int(p) for p in number.split(".")], pre == "", pre


def newest(versions: list[str]) -> str:
    return max(versions, key=key)
