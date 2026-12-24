class Cache:
    def __init__(self, fetch):
        self.fetch = fetch      # async function: key -> value
        self.values = {}
        self.hits = 0

    async def get(self, key):
        if key in self.values:
            self.hits += 1
            return self.values[key]
        value = await self.fetch(key)
        self.values[key] = value
        return value
