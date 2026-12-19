CXXFLAGS += -std=c++23 -O2 -fPIC $(shell pkg-config --cflags hyprland)

history-strip-1.13.so: window-strip.cpp Makefile /usr/include/hyprland/src/version.h
	$(CXX) $(CXXFLAGS) -shared $< -o $@.tmp $(shell pkg-config --libs hyprutils) && mv $@.tmp $@
