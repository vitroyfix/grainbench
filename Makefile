.PHONY: test fixtures clean

# Synthetic clips -> fixtures/out/
fixtures:
	./fixtures/make_av1_fixtures.sh

test:
	python3 -m unittest discover -s tests -v

clean:
	rm -rf fixtures/out
