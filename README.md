# ZBattle II

ZBattle II is a directory for ZSNES servers and waiting games. It serves a web page, JSON APIs, and the ZSNES lobby protocol over TCP and reliable UDP. It runs on Python 3.7 or newer with the standard library.

```sh
python3 zbattle.py --host 0.0.0.0 --port 8080 --config config.example.json
```

Native clients connect on port `7846` by default. The enhanced browser displays server details for a selected server and server and room details for a selected waiting game. [Registration and API guide](DIRECTORY.md)

Run `python3 -B test-directory.py --standalone` on Linux or Windows to exercise HTTP, TCP and UDP with a local fixture publisher. Pass `--server PATH` instead to exercise automatic registration using a real zlinker-rs build. The optional `test-windows.py` exercises the graphical ZSNES-N browser when the other two checkouts are available.
