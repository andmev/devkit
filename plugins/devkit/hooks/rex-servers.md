# Dev servers and watchers in Rex

- They run for hours: a `server` tab with a shell (`rex window new server --focus=false --keep-open --json`),
  started with `rex send`.
- A server is ready when `rex block call -b <block> ports` lists its port; then report the port. A watcher that
  opens no port (`tsc --watch`) is ready when its output says so.
- `rex open http://localhost:<port>` only when the user wants to see it.
- A file in the devkit store holds a result; a pane is for watching.
