# TenantCore

Provision organizations, manage membership and evaluate permissions against the current database state.

```python
import asyncio
from auth_core import AccessPolicy, Principal
from storage_core import Database
from tenant_core import Directory


async def main():
    async with Database() as db:
        directory = Directory(db, {"reader"})
        await directory.initialize()
        await directory.provision("org", "Example", "manager")
        owner = Principal("manager", "org", frozenset())
        await directory.membership(owner, "member", "reader")
        member = Principal("member", "org", frozenset())
        effective = await directory.authorize(
            member, "org", AccessPolicy({"reader": {"read"}}), "read"
        )
        assert effective.roles == {"reader"}


asyncio.run(main())
```

Only trusted platform code should provision tenants or change their active state. Supply authenticated principals to membership checks. Only the stored owner may change other members. Passing None as the role revokes access. Apply the authorized tenant to every subsequent storage, messaging and search operation.
