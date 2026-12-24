/* LD_PRELOAD: the wall clock moves by the offset (seconds, int64) in $KT_CLOCK, shared by every container of the
   practice stack. Monotonic clocks (timeouts) stay real. The file is mapped, so a new offset counts at once. */
#define _GNU_SOURCE
#include <dlfcn.h>
#include <fcntl.h>
#include <stdint.h>
#include <stdlib.h>
#include <sys/mman.h>
#include <sys/syscall.h>
#include <sys/time.h>
#include <time.h>
#include <unistd.h>

static volatile int64_t *shared;
static volatile int ready;

static int64_t offset(void) {
  if (!ready) {
    const char *path = getenv("KT_CLOCK");
    int fd = path ? open(path, O_RDONLY) : -1;
    if (fd >= 0) {
      void *p = mmap(0, 8, PROT_READ, MAP_SHARED, fd, 0);
      close(fd);
      if (p != MAP_FAILED) shared = p;
    }
    ready = shared || !path; /* the file may not be there yet */
  }
  return shared ? *shared : 0;
}

int clock_gettime(clockid_t id, struct timespec *ts) {
  int r = syscall(SYS_clock_gettime, id, ts);
  if (r == 0 && (id == CLOCK_REALTIME || id == CLOCK_REALTIME_COARSE)) ts->tv_sec += offset();
  return r;
}
int gettimeofday(struct timeval *restrict tv, void *restrict tz) {
  struct timespec ts;
  (void)tz;
  if (clock_gettime(CLOCK_REALTIME, &ts)) return -1;
  if (tv) { tv->tv_sec = ts.tv_sec; tv->tv_usec = ts.tv_nsec / 1000; }
  return 0;
}
time_t time(time_t *t) {
  struct timespec ts;
  clock_gettime(CLOCK_REALTIME, &ts);
  if (t) *t = ts.tv_sec;
  return ts.tv_sec;
}
