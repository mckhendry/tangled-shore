from names import valid

assert valid("ana_01")
assert not valid("ab")
assert not valid("a" * 17)
assert not valid("Ana")
assert not valid("ana\nbo")
print("ok")
