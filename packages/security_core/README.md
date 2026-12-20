# SecurityCore

Resolve environment secrets, encrypt values before sending them to a SecureStore, and apply explicit allow and deny rules.

```python
from security_core import Policy, Rule

policy = Policy(
    [
        Rule("edit", True, lambda user: user["editor"]),
        Rule("edit", False, lambda user: user["blocked"]),
    ]
)
assert policy.allows("edit", {"editor": True, "blocked": False})
assert not policy.allows("edit", {"editor": True, "blocked": True})
```

Use `Secret.from_env(name)` and reveal the value only at the consuming boundary. Construct `Vault(store, namespace, keys)` with a StorageCore secure store and Fernet keys from a separate secret manager. Use `await vault.put(name, secret)`, `get`, `rotate` and `remove`. The first key encrypts. To rotate, temporarily supply the new key followed by existing keys, rewrap values and verify before removing old keys. Coordinate concurrent writers during rotation. A secret wrapper redacts its representation only.
