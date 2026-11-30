import asyncio
from telethon import TelegramClient
from telethon.tl.functions.channels import JoinChannelRequest
from telethon.tl.functions.messages import ImportChatInviteRequest


class TgParser:
    def __init__(self, api_id: int, api_hash: str, session_name: str = 'parser_session'):
        self.api_id = api_id
        self.proxy = {
            'proxy_type': 'http',
            'addr': '193.111.152.89',
            'port': 5014,
            'username': 'user325184',
            'password': 'q5ednk'}
        self.api_hash = api_hash
        self.client = TelegramClient(session_name, api_id, api_hash, proxy=self.proxy)
        self.channels = []
        self.limits = []


    async def join_channel(self, target: str):
        try:
            if '+' in target or 'joinchat/' in target:
                invite_hash = target.split('+')[-1].split('joinchat/')[-1].strip('/')
                await self.client(ImportChatInviteRequest(invite_hash))
                print(f'✅ Вступили в приватный канал: {target}')
            else:
                entity = await self.client.get_entity(target)
                await self.client(JoinChannelRequest(entity))
                print(f'✅ Подписались на канал: {target}')
        except Exception as e:
            print(f'ℹ️ Статус подписки ({target}): {e}')

    async def parse_posts(self):
        await self.client.start()

        parsed_data = []

        for target in self.channels:
            limit = self.limits[self.channels.index(target)]
            await self.join_channel(target)


            channel = await self.client.get_entity(target)

            title = getattr(channel, 'title', target)
            print(f'📥 Собираю последние {limit} постов из "{title}"...')

            async for message in self.client.iter_messages(channel, limit=limit):
                if not message.text and not message.media:
                    continue  # сервисные сообщения

                username = getattr(channel, 'username', None)
                post_info = {
                    'username': username,
                    'id': message.id,
                    'date': message.date.strftime('%Y-%m-%d %H:%M:%S'),
                    'text': message.text or '',
                    'views': message.views,
                    'forwards': message.forwards,
                    'has_media': bool(message.media),
                    'link': f'https://t.me/{username}/{message.id}' if username else None,
                }
                parsed_data.append(post_info)

            print(f'✅ Собрано постов: {len(parsed_data)}')

        return parsed_data

    async def close(self):
        await self.client.disconnect()

    async def add_channel(self, channel):
        self.channels.append(channel)

    async def add_limits(self, limit: int):
        self.limits.append(limit)


async def main():
    API_ID = 24142375
    API_HASH = '9037a2bf32f0bbe12b9f666afa32445a'
    TARGET_CHANNEL = 'durov'
    POSTS_LIMIT = 50

    parser = TgParser(API_ID, API_HASH)
    try:
        await parser.add_channel(TARGET_CHANNEL)
        posts = await parser.parse_posts()
        # Работайте с posts напрямую, например:
        for p in posts[:3]:
            print(p['date'], p['views'], p['text'][:60].replace('\n', ' '))
    finally:
        await parser.close()


if __name__ == '__main__':
    asyncio.run(main())