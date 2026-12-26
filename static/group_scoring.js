(function () {
  "use strict";

  const fieldNames = [
    "exact_points",
    "goal_difference_points",
    "tendency_points",
    "incorrect_points"
  ];

  function parsePresetValues(radio) {
    const rawValues = radio.dataset.scoringValues;

    if (!rawValues) {
      return null;
    }

    const values = rawValues.split(",").map(Number);

    if (
      values.length !== fieldNames.length
      || values.some((value) => !Number.isFinite(value))
    ) {
      return null;
    }

    return values;
  }

  function initializeScoringForm(form) {
    const fields = fieldNames.map((name) => form.elements.namedItem(name));
    const radios = Array.from(
      form.querySelectorAll('input[name="preset"]')
    );
    const customRadio = radios.find(
      (radio) => radio.dataset.scoringCustom === "true"
    );
    const status = document.querySelector(
      "[data-scoring-preview-status]"
    );

    if (fields.some((field) => !field) || radios.length === 0) {
      return;
    }

    function currentValues() {
      return fields.map((field) => Number(field.value));
    }

    function updateSummary() {
      fieldNames.forEach((name, index) => {
        const output = document.querySelector(
          `[data-scoring-summary="${name}"]`
        );

        if (output) {
          output.textContent = fields[index].value;
        }
      });
    }

    function markAsPreview() {
      updateSummary();

      if (status) {
        status.hidden = false;
      }
    }

    function selectMatchingPreset() {
      const values = currentValues();
      const matchingRadio = radios.find((radio) => {
        const presetValues = parsePresetValues(radio);

        return presetValues !== null && presetValues.every(
          (value, index) => value === values[index]
        );
      });

      if (matchingRadio) {
        matchingRadio.checked = true;
      } else if (customRadio) {
        customRadio.checked = true;
      }
    }

    radios.forEach((radio) => {
      radio.addEventListener("change", function () {
        const values = parsePresetValues(radio);

        if (!radio.checked || values === null) {
          return;
        }

        fields.forEach((field, index) => {
          field.value = String(values[index]);
        });
        markAsPreview();
      });
    });

    fields.forEach((field) => {
      field.addEventListener("input", function () {
        selectMatchingPreset();
        markAsPreview();
      });
    });

    selectMatchingPreset();
    updateSummary();
  }

  document.querySelectorAll("[data-group-scoring-form]").forEach(
    initializeScoringForm
  );
})();
