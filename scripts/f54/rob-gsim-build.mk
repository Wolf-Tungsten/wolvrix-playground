# Keep translation units parallel even when the parent serializes workloads.
SOURCES := $(sort $(wildcard $(MODEL)/model/*.cpp))
OBJECTS := $(patsubst $(MODEL)/model/%.cpp,$(MODEL)/obj/%.o,$(SOURCES))

.PHONY: all
all: $(OBJECTS)
	@test -n "$(strip $(OBJECTS))"
	@printf '%s\n' $(OBJECTS) >"$(MODEL)/objects.rsp"

$(MODEL)/obj/%.o: $(MODEL)/model/%.cpp $(MODEL)/model/Rob.h
	$(CXX) $(CXXFLAGS) -I"$(MODEL)/model" -c "$<" -o "$@"
