def __getattr__(name: str):
    if name == "AITraderRuntime":
        from .runtime import AITraderRuntime

        return AITraderRuntime
    raise AttributeError(name)


__all__ = ["AITraderRuntime"]
