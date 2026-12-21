# Contributing

Bug reports, ideas and pull requests are all welcome.

## Report a problem or an idea

Open an [issue](https://github.com/ademeure/cudaexplorer/issues) with the smallest example that shows it. The
template says what helps. Leave out tokens, private links, installation records and code you can't share. For a
security problem, follow [docs/SECURITY.md](../docs/SECURITY.md) instead.

## Send a change

This repository is published in large combined commits from the repository we develop in, so we don't merge pull
requests here. We read each one, carry the change over, and close the pull request with a link to the commit that
ships it. That commit credits you as a co-author.

Keep a pull request to one change, and say what you changed and how you checked it. `make test` takes about ten
seconds and needs only Git, Make and [uv](https://docs.astral.sh/uv/). [docs/development.md](../docs/development.md)
explains how to build the native tools and run the other tests. Changes to installers, build scripts and workflows get
the closest reading, so they take longer.
