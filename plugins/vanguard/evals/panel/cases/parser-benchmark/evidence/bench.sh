#!/bin/sh
# Each input file is read from the network drive.
for f in inputs/*.json; do
  ./old_parser "$f" >> old.txt   # prints milliseconds, reading the file included
  ./new_parser "$f" >> new.txt
done
