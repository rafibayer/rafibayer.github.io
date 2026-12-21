# My github pages blog!

Live at: [rafibayer.github.io](https://rafibayer.github.io/)

# Forked From: minima

*Minima is a one-size-fits-all Jekyll theme for writers*. It's Jekyll's default (and first) theme. It's what you get when you run `jekyll new`.

## Countdown photos

Install the Python dependencies once with `python -m pip install -r script/countdown-requirements.txt`.

- Run `make decrypt` to create `images/countdown/_local/` and restore the numbered JPEGs for browsing in File Explorer.
- Drop new photos into `images/countdown/_local/inbox/`, then run `make encrypt`. Common formats including HEIC, PNG, JPEG, WebP and AVIF work. The command assigns the next numeric slot, writes the encrypted JPEG and local preview, and archives the original under `_local/originals/` with its assigned number and original extension.
- Edit an existing numbered JPEG in `_local/`, then run `make encrypt` to publish the edit. Unchanged JPEGs keep their existing encrypted files.
- Run `make check-photos` to verify the encrypted photos and see pending imports or edits.
- Run `make install-photo-hook` to install the pre-commit check in this checkout. It rejects plaintext or invalid encrypted photos staged in `images/countdown/`.

The `_local/` directory is ignored by Git and excluded from Jekyll. Jekyll discovers the numbered `.enc` files when building the site, so the rotation updates automatically. Commit the new or changed `.enc` files to publish the updates.

Decryption preserves edited local copies. To explicitly discard a local edit and restore its published JPEG, run `python script/countdown_photos.py decrypt --overwrite` (this restores all conflicting local previews). The full-quality imports in `_local/originals/` are local files, so back them up separately if you want to retain them.
