"""DB-backed runtime configuration with typed, bounded fields."""

from ..db import ConfigEntry

SCHEMA = {
    "max_sessions": dict(type=int, default=16, min=1, max=256,
                         help="Maximum concurrently active simulation sessions"),
    "default_speed": dict(type=float, default=8.0, min=0.2, max=200.0,
                          help="Default autoplay speed (steps per second)"),
    "max_speed": dict(type=float, default=60.0, min=1.0, max=500.0,
                      help="Upper bound on autoplay speed"),
    "max_experiment_episodes": dict(type=int, default=600, min=1, max=20000,
                                    help="Largest experiment (agents x families x seeds)"),
}


class RuntimeConfig:
    def __init__(self, db):
        self.db = db
        self._cache = {}
        self.reload()

    def reload(self):
        vals = {k: v["default"] for k, v in SCHEMA.items()}
        with self.db.Session() as s:
            for row in s.query(ConfigEntry).all():
                if row.key in SCHEMA:
                    vals[row.key] = row.value["v"]
        self._cache = vals

    def get(self, key):
        return self._cache[key]

    def all(self):
        return [dict(key=k, value=self._cache[k], default=v["default"], min=v["min"],
                     max=v["max"], type=v["type"].__name__, help=v["help"]) for k, v in SCHEMA.items()]

    def update(self, changes):
        errors = {}
        clean = {}
        for k, v in changes.items():
            spec = SCHEMA.get(k)
            if spec is None:
                errors[k] = "unknown setting"
                continue
            if spec["type"] is int and (type(v) is not int):
                errors[k] = "must be an integer"
                continue
            if spec["type"] is float and type(v) not in (int, float):
                errors[k] = "must be a number"
                continue
            if not spec["min"] <= v <= spec["max"]:
                errors[k] = "must be within [%s, %s]" % (spec["min"], spec["max"])
                continue
            clean[k] = spec["type"](v)
        if errors:
            raise ValueError(errors)
        with self.db.Session() as s:
            for k, v in clean.items():
                row = s.get(ConfigEntry, k)
                if row is None:
                    s.add(ConfigEntry(key=k, value={"v": v}))
                else:
                    row.value = {"v": v}
            s.commit()
        self.reload()
        return self.all()
