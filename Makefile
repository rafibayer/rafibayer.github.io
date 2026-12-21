.PHONY: serve encrypt decrypt check-photos install-photo-hook

PYTHON ?= python

serve:
	bundle exec jekyll serve

encrypt:
	$(PYTHON) script/countdown_photos.py encrypt

decrypt:
	$(PYTHON) script/countdown_photos.py decrypt

check-photos:
	$(PYTHON) script/countdown_photos.py check

install-photo-hook:
	$(PYTHON) script/countdown_photos.py install-hook
