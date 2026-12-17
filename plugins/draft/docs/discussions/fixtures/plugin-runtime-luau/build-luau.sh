#!/usr/bin/env bash
# Usage: copy the fixtures to a scratch directory, cd there, and pass an
# absolute path for a verified checkout of luau-lang/luau at tag 0.750.
set -euo pipefail
src="${1:?absolute Luau source directory}"
mkdir -p obj
inc=()
for p in Common Ast Bytecode VM Compiler; do inc+=("-I$src/$p/include"); done
objects=()
while IFS= read -r f; do
    rel="${f#"$src/"}"
    o="obj/${rel//\//_}.o"
    g++ -O2 -DNDEBUG -std=c++17 -fPIC -fvisibility=hidden "${inc[@]}" -c "$f" -o "$o"
    objects+=("$o")
done < <(find "$src"/{Common,Ast,Bytecode,VM,Compiler}/src -name '*.cpp'; printf '%s\n' adapter.cpp)
g++ -shared -o libdraft_luau.so "${objects[@]}"
strip --strip-unneeded libdraft_luau.so
