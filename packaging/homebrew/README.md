# Homebrew formula template

This formula is a template and has not been published. It installs the Python dependencies into a private virtual environment with uv.

Before publishing:

1. Create a release and compute the release archive's SHA-256.
2. Replace `url`, `version` and `sha256` in `logic-studio-mcp.rb`.
3. Add license metadata if the owner chooses a license.
4. Homebrew normally builds without network access. Convert the dependency installation to pinned Homebrew resources (`Language::Python::Virtualenv`), or separately allow the required network access, before submitting to a tap.
5. Run `brew audit --strict --online` and `brew test` locally.

The project URL assumes the repository remains at `jsookikian/logic-studio-mcp`.
