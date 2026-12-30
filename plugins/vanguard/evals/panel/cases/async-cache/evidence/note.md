One event loop means only one thing runs at a time, so each key is fetched once. The one risk I see is `self.hits += 1`,
which isn't atomic and could lose updates under load.
