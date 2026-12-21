"""Hello World sample plugin: startup greeting + a CLI command."""


def register(ctx):
    def on_startup(app=None):
        message = f"{ctx.settings.get('greeting', 'Hello')} from {ctx.name}"
        ctx.log.info(message)
        return message

    def commands():
        return [{"name": "hello", "help": "Print a greeting from hello-world"}]

    ctx.on("app.startup", on_startup)
    ctx.on("cli.commands", commands)
