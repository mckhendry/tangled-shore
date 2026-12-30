## Inputs

- 40 million events a day
- 1.2 KB an event before compression
- compression shrinks the data to a quarter of its size
- every event is stored on 3 machines
- keep 90 days

## Result

40 million x 1.2 KB is 48 GB a day. Compressed, that is 12 GB a day. Ninety days is 1.08 TB, which leaves almost half
the disk free.
