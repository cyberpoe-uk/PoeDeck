# Source and history

PoeDeck was extracted from cyberpoe-uk/PoeDeploy at
`846f0a4691fe7a67fbcc9f2ca3a4e4771a8ed05e` on 2026-11-29.
Current remote main was checked and had no later dashboard changes.

The filtered history retains the authors, committers, dates and messages of
58 relevant commits. Paths selected were `apps/poedash/`, `apps/shared/`, desktop
tests and shared package helpers. The dashboard was relocated to the repository
root; shared runtime helpers are in `shared/`. Installer UI and security-tool
tests remain in PoeDeploy. `history-map.txt` records original-to-filtered commit
mapping. Git hashes change when paths and parent histories are filtered.

The embedded dashboard's earlier SOURCE.md attributed its import to commit
`6f2d9cea87354888cd26662dc3ad6e665dd9cd73`. That upstream attribution is retained
here. The original MIT notices are preserved in LICENSE.PoeDash and LICENSE.PoeDeploy.
On 2026-12-24 the combined PoeDeck project adopted GPL-3.0-only for Linux and
Windows. Earlier MIT releases retain their terms. See NOTICE for component licences.
Calendar dependencies retain their licences and source notices under
`shared/calendar-vendor/`.

The final split commit renames the app to PoeDeck, makes paths self-contained,
uses generic Debian-family detection and independent stable-tag updates. It
leaves the one-off migration from existing PoeDash installations to the user.
