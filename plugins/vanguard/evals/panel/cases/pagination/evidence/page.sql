SELECT id, created_at, total
FROM orders
WHERE created_at > :last_seen
ORDER BY created_at, id
LIMIT :page_size;
