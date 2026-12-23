A reviewer wrote: "Classic boundary bug. Because old entries are dropped with `<=`, a burst just before the edge and
another just after it can put twice the limit inside one window. Also, hammering the endpoint keeps the caller locked
out, since every attempt lands in the queue."
