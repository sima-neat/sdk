/* The smifb stand-in for CI's real-sbp build of pib package: it compiles in the kernel commit
 * that the kernel headers in its sysroot name, so CI can tell which headers it was built against. */
#include <pib-fixture.h>

const char pib_fixture_kernel[] = PIB_FIXTURE_KERNEL;
