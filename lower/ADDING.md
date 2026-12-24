# Add the forms of another kind of hardware

Write one file, `YOUR_FOLDER/lower.py`, at the top of the project. The command and the agents' tool find it by looking, so nothing else
needs to change. It makes the document that [FORMAT.md](FORMAT.md) describes. `cpu/lower.py` is a full example.

```python
TITLE = "Loom"                                  # what people call it
SUFFIXES = (".loom",)                           # the files it takes
NAMED = (".c",)                                 # optional: files it takes only when --on names it, because they are usually another's
OPTIONS = {"flags": "the compiler's flags"}     # its own options and what each is; each becomes --flags on the command line

class Refused(Exception):                       # anything the person can act on, in plain words: a missing tool, a failing build
    pass

def ready():                                    # can it run here, and if not, what to do about it
    return True, ""

def targets(suffix):                            # id to name, the usual one first
    return {"l1": "Loom L1"}

def lower(path, target, options):               # the document. `options` holds only the ones that were given, as text
    ...
```

Check it: `python3 explorer.py lower a.loom --list`. The document is checked against FORMAT.md every time, and mistakes are named.

## What makes a good one

- **Ask the same tools for the same build.** Take the compiler, flags and target from what the explorer already uses. Then compare the final
  code with a build that wrote no steps, and mark the forms `rebuilt` where they differ or where you can't tell.
- **Use what the tool says.** Links from its debug information are `emitted`. Links you worked out are `matched`, and the page shows them as uncertain.
- **Keep every pass.** One that changed nothing stays, as a name. Give `before` and `after` as the whole function, since people read either in full.
- **Say what can't be shown** in `missing`, with the reason and what it would take. It appears in the list of forms, greyed; give `after` when you know which form it would come after.
- **Keep it to the user's function,** and remove what differs from build to build, such as addresses, so that a difference is a real one.
- **An example from a vendor's documents** is `published`, has no form of the user's above it, and says in `note` where it is from and which version.
- **Test it** with a kernel so small that you know which line each instruction comes from, as `explorer_tests/test_lower.py` does.

Kernels run only in the explorer's sandbox. If a tool costs money or sends the source elsewhere, refuse and say so.

## Showing it on a page

Serve `lower/web/lower.js` and `lower.css` beside `cpu/web/shell.js`, `shell.css` and `studio_tokens.css`. Load the page's shell first. Then:

```js
const view = KXLower.mount(document.querySelector("#lower"), {
  onClose: () => …,                             // adds a Back button
  onPlace: (place) => …,                        // the choice changed: put KXLower.query(place) in the address
  controls: …,                                  // elements of your own for the bar, such as a target picker
});
view.wait("Compiling…");
view.show(doc, KXLower.place(new URLSearchParams(location.hash.slice(1))));       // or view.fail(message)
```

Put `view.commands()` in the page's ⌘K list. The view remembers the choice for each target by its `target.name`. It names no hardware and must
stay so: `lower/tests/test_page.py` runs it with a made-up chip, and `python3 lower/tests/test_page.py FOLDER` writes that page for you to look at.
