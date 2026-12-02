# The kernel stand-in for CI's real-sbp build (ci/check-sbp-build.py), which pib package builds
# with the kernel's recipe shape (sbp's simaai.makefile: make -C <source> O=<build> bindeb-pkg)
# in seconds. Like the kernel's bindeb-pkg, it leaves linux-image, linux-headers and
# linux-libc-dev next to the build tree (builddeb.sh).
O ?= $(CURDIR)
KERNELRELEASE ?= 6.18.3-modalix

bindeb-pkg:
	sh $(CURDIR)/builddeb.sh $(CURDIR) $(abspath $(O)) $(KERNELRELEASE)

# sbp's buildclean: like the kernel's make clean, it keeps .version
clean:
	rm -rf $(abspath $(O))/staging

.PHONY: bindeb-pkg clean
