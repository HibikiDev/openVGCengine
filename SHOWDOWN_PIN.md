# Pokémon Showdown pin

The engine ports Pokémon Showdown's simulator at one commit, and the buddy's server is built from the same commit: use exactly
this one (a newer Showdown may differ in mechanics and in its format list).

- **Repo:** https://github.com/smogon/pokemon-showdown
- **Commit:** `71f3f3178ae50583272f9686a29c6c3a877f3e6f`

```sh
git clone https://github.com/smogon/pokemon-showdown vendor/pokemon-showdown
git -C vendor/pokemon-showdown checkout 71f3f3178ae50583272f9686a29c6c3a877f3e6f
(cd vendor/pokemon-showdown && npm ci --omit=dev && node build)
```
