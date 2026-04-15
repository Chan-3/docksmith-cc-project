# Docksmith

`docksmith` is a small Docker-like build and runtime system.

## What Exists By Default

When you open the project folder, you should see these main items:

- `docksmith.py`
  - entry point that starts the CLI
- `docksmith/`
  - the implementation package
- `examples/`
  - sample build context and demo app
- `README.md`
  - this guide

Inside `docksmith/`:

- `cli.py`
  - parses commands such as `import-base`, `build`, `images`, `run`, and `rmi`
- `parser.py`
  - reads the `Docksmithfile`
- `builder.py`
  - executes build instructions, handles cache, creates layers, and writes the image manifest
- `storage.py`
  - reads and writes image manifests, layers, cache files, and temporary roots
- `runtime.py`
  - reconstructs a filesystem from layers and runs the container command inside it
- `types.py`
  - shared data structures
- `utils.py`
  - helper functions for hashing, JSON, and timestamps
- `__init__.py`
  - marks the folder as a Python package

Inside `examples/hello/`:

- `Docksmithfile`
  - the build recipe
- `message.txt`
  - sample source file copied into the image

## What Docksmith Builds

Docksmith builds an image from a `Docksmithfile`.

It stores:

- image manifests in `.docksmith/images/`
- tar layers in `.docksmith/layers/`
- cache metadata in `.docksmith/cache/`
- imported base rootfs data in `.docksmith/bases/`
- temporary build filesystems in `.docksmith/build_roots/`
- temporary runtime filesystems in `.docksmith/run_roots/`

## Why `--store-root` Exists

`--store-root` tells Docksmith where to keep its local image store.

Example:

```bash
python3 docksmith.py --store-root .docksmith images
```

This means:

- use `.docksmith/` as the local store
- save images, layers, cache, and temp roots there
- keep all build output separate from the source files

If you change `--store-root`, Docksmith uses a different local store folder.

## What The Build File Does

The build file is `examples/hello/Docksmithfile`.

It contains these instructions:

- `FROM alpine:latest`
  - start from a local base image
- `WORKDIR /app`
  - set the working directory inside the image
- `COPY message.txt /app/message.txt`
  - copy a file from the host project into the image
- `ENV APP_NAME=Docksmith`
  - store an environment variable in the image config
- `RUN mkdir -p /app/data && echo ready > /app/data/status.txt`
  - execute a command inside the image filesystem and store the result as a layer
- `CMD ["/bin/sh", "-lc", "echo Running $APP_NAME && cat /app/message.txt && cat /app/data/status.txt"]`
  - store the default runtime command

Why some instructions create layers:

- `COPY` changes the filesystem, so it creates a new layer
- `RUN` changes the filesystem, so it creates a new layer

Why some instructions do not create layers:

- `WORKDIR`, `ENV`, and `CMD` only change config
- they do not add or modify files directly

## Step By Step Commands

### 1. Go to the project folder

```bash
cd ~/CCproject
```

What this does:

- moves you into the Docksmith project root

Where to look:

- terminal prompt should now show `~/CCproject`

### 2. Create the base rootfs folder

```bash
mkdir -p .docksmith/bases/alpine_latest/bin
mkdir -p .docksmith/bases/alpine_latest/usr/bin
mkdir -p .docksmith/bases/alpine_latest/lib/x86_64-linux-gnu
mkdir -p .docksmith/bases/alpine_latest/lib64
```

What this does:

- creates the local base filesystem that `FROM alpine:latest` will use

Why this is needed:

- the project starts from a local base image
- it does not download the base image automatically

Where to look:

- `.docksmith/bases/alpine_latest/`

### 3. Put the required tools into the base rootfs

```bash
cp /usr/bin/dash .docksmith/bases/alpine_latest/usr/bin/dash
cp /usr/bin/mkdir .docksmith/bases/alpine_latest/usr/bin/mkdir
cp /usr/bin/cat .docksmith/bases/alpine_latest/usr/bin/cat
ln -sf /usr/bin/dash .docksmith/bases/alpine_latest/bin/sh
```

What this does:

- adds the shell and small command-line tools needed by the sample app

Why:

- `RUN` needs `/bin/sh`
- the sample `RUN` uses `mkdir`
- the sample `CMD` uses `cat`

Where to look:

- `.docksmith/bases/alpine_latest/bin/sh`
- `.docksmith/bases/alpine_latest/usr/bin/dash`
- `.docksmith/bases/alpine_latest/usr/bin/mkdir`
- `.docksmith/bases/alpine_latest/usr/bin/cat`

### 4. Copy the required shared libraries

```bash
cp /lib/x86_64-linux-gnu/libc.so.6 .docksmith/bases/alpine_latest/lib/x86_64-linux-gnu/
cp /lib/x86_64-linux-gnu/libselinux.so.1 .docksmith/bases/alpine_latest/lib/x86_64-linux-gnu/
cp /lib/x86_64-linux-gnu/libpcre2-8.so.0 .docksmith/bases/alpine_latest/lib/x86_64-linux-gnu/
cp /lib64/ld-linux-x86-64.so.2 .docksmith/bases/alpine_latest/lib64/
```

What this does:

- copies the runtime libraries that those binaries need

Why:

- executables will not run unless their shared libraries exist too

Where to look:

- `.docksmith/bases/alpine_latest/lib/x86_64-linux-gnu/`
- `.docksmith/bases/alpine_latest/lib64/`

### 5. Verify the base rootfs exists

```bash
find .docksmith/bases/alpine_latest -maxdepth 3 | sort
```

What this does:

- shows the base filesystem tree

Why:

- if this folder is wrong or empty, `FROM alpine:latest` will fail

Where to look:

- terminal output

### 6. Import the base image into Docksmith

```bash
python3 docksmith.py --store-root .docksmith import-base alpine:latest .docksmith/bases/alpine_latest
```

What this does:

- converts the rootfs folder into a local Docksmith image
- stores the layer in `.docksmith/layers/`
- stores the manifest in `.docksmith/images/`

Why:

- `FROM alpine:latest` must resolve from the local store

Where to look:

- `.docksmith/images/alpine_latest.json`
- `.docksmith/layers/`
- terminal output

### 7. Check that the base image was stored

```bash
python3 docksmith.py --store-root .docksmith images
```

What this does:

- lists the images stored in the local store

Why:

- confirms that `alpine:latest` is available before build starts

Where to look:

- terminal output

### 8. Build the sample image for the first time

```bash
sudo python3 docksmith.py --store-root .docksmith build -t hello:latest examples/hello
```

What this does:

- reads the `Docksmithfile`
- processes each instruction from top to bottom
- creates image layers for `COPY` and `RUN`
- saves the final image as `hello:latest`

Why `sudo`:

- `RUN` uses `chroot`
- `chroot` needs Linux privileges

Where to look:

- terminal output for `CACHE MISS`
- `.docksmith/images/hello_latest.json`
- `.docksmith/layers/`
- `.docksmith/cache/`

What to expect:

- `COPY` should show `CACHE MISS`
- `RUN` should show `CACHE MISS`
- `WORKDIR`, `ENV`, and `CMD` should say config updated

### 9. List the images again

```bash
python3 docksmith.py --store-root .docksmith images
```

What this does:

- shows both `alpine:latest` and `hello:latest`

Where to look:

- terminal output

### 10. Run the image

```bash
sudo python3 docksmith.py --store-root .docksmith run hello:latest
```

What this does:

- extracts the saved layers into a temporary filesystem
- runs the image `CMD` inside that filesystem
- cleans up the temporary root when done

Why:

- this proves the image can run independently of the source folder

Where to look:

- terminal output
- `.docksmith/run_roots/` while it runs

### 11. Run with an env override

```bash
sudo python3 docksmith.py --store-root .docksmith run -e APP_NAME=Custom hello:latest
```

What this does:

- overrides the image env only for this run

Why:

- `-e` has priority over the saved `ENV`

Where to look:

- terminal output

### 12. Rebuild without changing anything

```bash
sudo python3 docksmith.py --store-root .docksmith build -t hello:latest examples/hello
```

What this does:

- checks the cache
- reuses the existing layers if inputs have not changed

Why:

- unchanged inputs should not create new layers

Where to look:

- terminal output for `CACHE HIT`
- `.docksmith/cache/`

### 13. Change a source file and rebuild

Edit:

- `examples/hello/message.txt`

Then run:

```bash
sudo python3 docksmith.py --store-root .docksmith build -t hello:latest examples/hello
```

What this does:

- changes the `COPY` input
- makes `COPY` miss
- makes `RUN` miss too because it depends on the earlier filesystem state

Why:

- a change in one step invalidates that step and all later dependent steps

Where to look:

- `examples/hello/message.txt`
- `.docksmith/cache/`
- `.docksmith/layers/`
- terminal output

### 14. Remove the image

```bash
python3 docksmith.py --store-root .docksmith rmi hello:latest
```

What this does:

- removes the image manifest
- removes the layer files listed by that image

Why:

- the spec says there is no reference counting
- deleting one image can remove shared layers too

Where to look:

- `.docksmith/images/`
- `.docksmith/layers/`

## Summary You Can Say

You can explain the project like this:

1. I first create a local base Linux filesystem.
2. I import that rootfs as `alpine:latest`.
3. I build `hello:latest` from the `Docksmithfile`.
4. `COPY` and `RUN` create new layers because they change the filesystem.
5. `WORKDIR`, `ENV`, and `CMD` only change configuration.
6. The image is stored locally as a manifest plus layers.
7. `images` shows the stored images.
8. `run` reconstructs the filesystem from layers and executes the command inside it.
9. Cache makes repeated builds faster by reusing unchanged layers.

## Notes

- this project is designed for Linux or WSL, not native Windows, because it uses `chroot`
- the base image must exist locally before the first build
- the project does not download libraries from the internet during build or run
- the base rootfs is prepared by copying local binaries and libraries from your existing system
