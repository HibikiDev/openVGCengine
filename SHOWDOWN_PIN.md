# Pokémon Showdown pin

The engine ports Pokémon Showdown's simulator at one commit, and the buddy's server is built from the same commit: use exactly
this one (a newer Showdown may differ in mechanics and in its format list).

- **Repo:** https://github.com/smogon/pokemon-showdown
- **Commit:** `d5a4a8f1e89e9a996bf72665daf12dd851b48bda`

```sh
git clone https://github.com/smogon/pokemon-showdown vendor/pokemon-showdown
git -C vendor/pokemon-showdown checkout d5a4a8f1e89e9a996bf72665daf12dd851b48bda
(cd vendor/pokemon-showdown && npm ci --omit=dev && node build)
```
