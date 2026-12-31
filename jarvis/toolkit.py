"""How a tool of the brain's is described."""


def tool(_name, _description, required=(), **properties):
    return {"name": _name, "description": _description, "inputSchema": {
        "type": "object", "properties": properties, "required": list(required), "additionalProperties": False}}


def text(description, **extra):
    return {"type": "string", "description": description, **extra}


def clip(value, limit):
    value = " ".join((value or "").split())
    return value if len(value) <= limit else value[:limit] + "…"
