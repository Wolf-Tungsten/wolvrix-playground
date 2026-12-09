sources := $(sort $(wildcard $(PROBE_SRC)/*.cpp))
objects := $(patsubst $(PROBE_SRC)/%.cpp,$(PROBE_OBJ)/%.o,$(sources))

.PHONY: objects overlay
objects: $(objects)

$(PROBE_OBJ)/%.o: $(PROBE_SRC)/%.cpp $(PROBE_SRC)/grhsim_pgo_probe_state.hpp
	$(CXX) -std=c++20 -O1 -march=native -pthread -I"$(PROBE_SRC)" -I"$(PROBE_PACKAGE)" -c "$<" -o "$@"

overlay:
	$(AR) -M < "$(PROBE_MRI)"
	$(AR) s "$(PROBE_ARCHIVE)"
