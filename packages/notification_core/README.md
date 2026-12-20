# NotificationCore

Route email, SMS and push through application-selected senders. A batch produces an ordered acceptance receipt per message.

```python
import asyncio
from notification_core import Channel, Notice, Router


class Preview:
    async def send(self, notice):
        print(notice.channel.value)


router = Router({Channel.PUSH: Preview()})
items = [Notice(Channel.PUSH, "example-device", "Ready")]
assert asyncio.run(router.batch(items))[0].accepted
```

Use `SMTP(host, sender, username=..., password=...)` for email over TLS. `Gateway(client, path)` posts JSON fields channel, recipient, subject and text with an Idempotency-Key header to your own HTTP gateway. Configure authentication on the NetworkCore client. Implement `Sender` for provider-specific payloads. Queue retries with stable message IDs and treat acceptance as distinct from final delivery.
