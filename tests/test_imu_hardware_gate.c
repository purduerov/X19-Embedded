/* Link the firmware acquisition code with no synthetic pose provider. */
#include "bmi270.h"
#include "lsm6dsoxtr.h"
#include <assert.h>

int main(void) {
    bmi270_dev_t bmi = {.status_flags = 3U};
    lsm6dsoxtr_dev_t lsm = {.status_flags = 3U};
    assert(bmi270_init(&bmi) == ROV_ERROR && bmi.status_flags == 0U);
    assert(bmi270_read_raw(&bmi) == ROV_ERROR);
    assert(lsm6dsoxtr_init(&lsm) == ROV_ERROR && lsm.status_flags == 0U);
    assert(lsm6dsoxtr_read_raw(&lsm) == ROV_ERROR);
    return 0;
}
