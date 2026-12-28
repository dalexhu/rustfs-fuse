#define _GNU_SOURCE
#include <assert.h>
#include <dirent.h>
#include <fcntl.h>
#include <stdio.h>
#include <string.h>
#include <unistd.h>

static void check(DIR *dir, int i) {
    struct dirent *row = readdir(dir);
    char name[32];
    snprintf(name, sizeof(name), "%05d", i);
    assert(row && !strcmp(row->d_name, name));
}

int main(int argc, char **argv) {
    assert(argc == 2);
    int fd = open(argv[1], O_DIRECTORY | O_RDONLY);
    assert(fd >= 0);
    _Alignas(struct dirent64) char buf[64];
    int i = -2;
    ssize_t bytes;
    while ((bytes = getdents64(fd, buf, sizeof(buf))) > 0) {
        for (int off = 0; off < bytes; ) {
            struct dirent64 *row = (void *)(buf + off);
            char name[32];
            snprintf(name, sizeof(name), "%05d", i);
            assert(!strcmp(row->d_name, i == -2 ? "." : i == -1 ? ".." : name));
            assert(row->d_reclen > 0);
            off += row->d_reclen;
            i++;
        }
    }
    assert(bytes == 0 && i == 10001);
    close(fd);
    DIR *a = opendir(argv[1]), *b = opendir(argv[1]);
    assert(a && b);
    assert(readdir(a) && readdir(a) && readdir(b) && readdir(b));
    check(a, 0);
    long cookie = telldir(a);
    for (i = 1; i <= 3000; i++) check(a, i);
    check(b, 0);
    seekdir(a, cookie);
    check(a, 1);
    check(b, 1);
    closedir(a);
    check(b, 2);
    closedir(b);
    puts("64-byte getdents64, seekdir and independent handles OK");
}
