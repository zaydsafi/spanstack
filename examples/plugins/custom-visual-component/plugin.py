"""Custom Visual Component sample plugin.

Contributes a ``pricing-table`` component definition to the visual
builder and a Studio panel descriptor.  Definitions are plain dicts so
hosts can render them however they like.
"""


def register(ctx):
    def components():
        return [
            {
                "type": "pricing-table",
                "label": "Pricing Table",
                "category": "commerce",
                "props": {
                    "currency": {"type": "string", "default": ctx.settings.get("currency", "USD")},
                    "plans": {"type": "array", "default": []},
                },
            }
        ]

    def panels():
        return [{"id": "pricing", "title": "Pricing", "icon": "tag"}]

    ctx.on("visual.components", components)
    ctx.on("studio.panels", panels)
