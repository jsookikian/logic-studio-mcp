# Logic Pro interface languages

`src/logic_studio_mcp/locale_strings.py` holds the central `STRINGS` table. Each key is an English interface string, and its value maps locale codes to translated strings. English covers the controls this server uses.

## Detection

The server detects Logic Pro's interface language in this order:

1. `LOGIC_MCP_LOCALE` environment variable, if set (for example `en`, `de` or `fr`).
2. The titles in the running Logic Pro menu bar.
3. Logic Pro's per-application language preference, then the macOS preferred languages.
4. English, if none of these can be read.

Detection is cached for ten seconds.

## Matching

Code refers to interface strings with `from .locale_strings import ui as _L` and `_L("File")`. This returns the canonical English key and raises an error if the key is absent from the table.

Accessibility readers pass their results through `read_ax()`, which converts known localized labels to the canonical English string. Text entered in text fields and the names on `AXLayoutItem` elements (tracks and regions) are preserved. The menu helpers also use `matches()`, `exact()` and `canonical()`. To obtain the label Logic displays, use `localized("File")` or `variants("File")`.

Add every new menu, button or control label to `STRINGS` and read it through these helpers.

## Included translations

The following German and French labels were checked against the English, German and French versions of Apple's Logic Pro User Guide page [Export tracks as audio files](https://support.apple.com/guide/logicpro/lgcpb27f70f9/mac) ([German](https://support.apple.com/de-de/guide/logicpro/lgcpb27f70f9/mac), [French](https://support.apple.com/fr-fr/guide/logicpro/lgcpb27f70f9/mac)):

| English | German | French |
| --- | --- | --- |
| File | Ablage | Fichier |
| Export | Exportieren | Exporter |
| All Tracks as Audio Files | Alle Spuren als Audiodateien | Toutes les pistes en fichiers audio |
| Save | Sichern | Enregistrer |

Other labels fall back to English. Non-English operation is **not yet live-verified**.

## Local additions

You can supply additional translations outside the repository in `~/.config/logic-studio-mcp/locale.json`, using the same structure:

```json
{
  "File": {"de": "Ablage"}
}
```

Reload or restart the server after changing this file. Add built-in translations only after verifying them against Apple documentation or the Logic Pro interface itself.
