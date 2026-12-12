Link to other projects as git submodules.

Add new submodule

  git submodule add <git_module_url.git>

To init submodule use

  git submodule update --init contrib/<name>

or

  git submodule update --init --recursive

Required
--------
- qrcode
- tagify

gphoto stuff is ready in integration branch "digie35" in libgphoto2 and python-gphoto2.
So we do not need patch sources.
