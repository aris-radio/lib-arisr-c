CC     ?= cc
CFLAGS ?= -O2
WARN    = -std=c99 -Wall -Wextra -pedantic -Iinclude
all: bin/libarisr.a bin/listen
bin/libarisr.a: source/arisr.c source/arisr_serial.c include/arisr.h
	@mkdir -p bin
	$(CC) $(WARN) $(CFLAGS) -c source/arisr.c -o bin/arisr.o
	$(CC) $(WARN) $(CFLAGS) -c source/arisr_serial.c -o bin/arisr_serial.o
	$(AR) rcs $@ bin/arisr.o bin/arisr_serial.o
bin/listen: examples/listen.c bin/libarisr.a
	$(CC) $(WARN) $(CFLAGS) $^ -o $@
# Without hardware: parsers of both drivers against a scripted module
test: all
	$(CC) $(WARN) -D_DEFAULT_SOURCE -g -fsanitize=address,undefined test/test_driver.c source/arisr.c -o bin/test_driver && ./bin/test_driver
	cd python && python3 -m unittest -v tests.test_arisr
# Needs firmware-core/emulation running
test-emulated: all
	$(CC) -std=gnu99 -Wall -Wextra -Iinclude -g -fsanitize=address,undefined test/test_emulated.c source/arisr.c -o bin/test_emulated && ./bin/test_emulated
clean:
	rm -rf bin
.PHONY: all test test-emulated clean
