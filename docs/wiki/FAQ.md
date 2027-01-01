# FAQ

### Is HomeHoard free?

Yes. It is open source, with the AGPL-3.0 license.

### Do I need Home Assistant?

No. HomeHoard is a complete web app in one Docker container. Home Assistant adds sensors, voice and automations.

### Does it need the internet or an account with a company?

No. Your data stays on your server. See
[what HomeHoard sends to the internet](Settings-and-Security.md#what-homehoard-sends-to-the-internet).

### Do I need AI?

No. Search, scanning, lending and reports work without it.

### How is it different from homebox?

HomeHoard is a rewrite of [homebox](https://github.com/hay-kot/homebox) in Python. It adds Home Assistant support,
an MCP server, bins that you can move with their contents, a vault for hidden items and stocktakes. You can import
your homebox items [with a CSV file](Reports-Import-and-Export.md#import-a-list).

### Is there a phone app?

There is no separate app. HomeHoard works in the browser of your phone and in the Home Assistant app.

### Can my family use it too?

Yes. See [Add a person](People-and-Sign-In.md#add-a-person).

### Can I hide a present from my family?

Yes. Use [the vault](The-Vault.md). It hides items in the app. It is not encryption: a person who can read the files on
the server or a backup can read them.

### Where is my data?

In `/data` in the container: one database file and a folder with your photos. See
[Backup and restore](Backup-and-Restore.md).

### SQLite or PostgreSQL?

SQLite, unless you already run a PostgreSQL server. HomeHoard uses it without setup.

### Does it run on a Raspberry Pi?

Yes, on a Raspberry Pi 5 with a 64-bit system. There is no 32-bit version.

### Can I use it for a business?

It is made for homes. [Production readiness](../production-readiness.md) says honestly what is missing for more.
