// Filtra las filas mientras se escribe, sin volver a cargar la página.
document.addEventListener("DOMContentLoaded", () => {
  const searchInput = document.getElementById("equipment-search");
  if (!searchInput) return;

  const rows = Array.from(document.querySelectorAll(".equipment-row"));
  const noResultsRow = document.getElementById("search-no-results");
  const resultCount = document.getElementById("search-result-count");

  function filterEquipment() {
    const searchTerm = searchInput.value.trim().toLocaleLowerCase();
    let visibleCount = 0;

    rows.forEach((row) => {
      const name = row.dataset.name || "";
      const serial = row.dataset.serial || "";
      const matches = name.includes(searchTerm) || serial.includes(searchTerm);

      row.hidden = !matches;
      if (matches) visibleCount += 1;
    });

    if (noResultsRow) {
      noResultsRow.hidden = visibleCount > 0 || rows.length === 0;
    }

    if (resultCount) {
      if (rows.length === 0) {
        resultCount.textContent = "No hay equipos registrados.";
      } else if (searchTerm) {
        resultCount.textContent = `${visibleCount} equipo(s) encontrado(s).`;
      } else {
        resultCount.textContent = `${visibleCount} equipo(s) en el inventario.`;
      }
    }
  }

  searchInput.addEventListener("input", filterEquipment);
  filterEquipment();
});
