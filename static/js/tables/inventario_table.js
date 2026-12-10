// Custom search filter for Category, Almacén & Estante in DataTables (only for inventario-table)
$.fn.dataTable.ext.search.push(
    function(settings, data, dataIndex) {
        if (settings.nTable.id !== 'inventario-table') {
            return true;
        }
        var selectedCat = $('#inventario-categoria').val();
        var selectedAlm = $('#inventario-almacen').val();
        var selectedEst = $('#inventario-estante').val();

        var row = settings.aoData[dataIndex].nTr;
        if (!row) return true;

        if (selectedCat) {
            var rowCatId = $(row).find('td.col-categoria').attr('data-categoria-id') || '';
            if (String(rowCatId) !== String(selectedCat)) {
                return false;
            }
        }

        if (selectedAlm) {
            var rowAlmId = $(row).find('td.col-ubicacion').attr('data-almacen-id') || '';
            if (String(rowAlmId) !== String(selectedAlm)) {
                return false;
            }
        }

        if (selectedEst) {
            var rowEstId = $(row).find('td.col-ubicacion').attr('data-estante-id') || '';
            if (selectedEst === '__sin_estante__') {
                if (rowEstId !== '') return false;
            } else if (String(rowEstId) !== String(selectedEst)) {
                return false;
            }
        }

        return true;
    }
);

$(document).ready(function() {
    // Extraer y remover la fila de estado vacío (evita warning TN/4)
    var emptyStateHtml = '';
    $('#inventario-table tbody tr').each(function () {
      if ($(this).find('td').length === 1 && $(this).find('td').attr('colspan')) {
        emptyStateHtml = $(this).find('td').html();
        $(this).remove();
      }
    });

    var table = window.initSBMDataTable('#inventario-table', {
        modulo: 'inventario',
        order: [[1, 'asc']], // Ordenar por nombre de herramienta por defecto
        columnDefs: [
            { orderable: false, targets: [4, 6] } // Ubicación (4) y Acciones (6) no ordenables
        ],
        pageLength: 10
    });

    // Inicializar tabla de Kardex dentro del modal si existe
    if ($('#modalKardexHistorial table').length) {
        window.initSBMDataTable('#modalKardexHistorial table', {
            modulo: 'inventario',
            order: [[0, 'desc']],
            pageLength: 10
        });
    }

    // Sincronizar opciones de estantes según el almacén seleccionado
    function sincronizarEstantesFiltro() {
        var almId = $('#inventario-almacen').val();
        var $estSelect = $('#inventario-estante');
        var currentEst = $estSelect.val();
        var stillValid = false;

        $estSelect.find('option').each(function() {
            var $opt = $(this);
            var optVal = $opt.val();
            if (!optVal || optVal === '__sin_estante__') {
                $opt.prop('hidden', false).prop('disabled', false);
                if (optVal === currentEst) stillValid = true;
                return;
            }
            var optAlm = String($opt.attr('data-almacen-id') || '');
            var visible = !almId || optAlm === String(almId);
            $opt.prop('hidden', !visible).prop('disabled', !visible);
            if (visible && optVal === currentEst) stillValid = true;
        });

        if (currentEst && !stillValid) {
            $estSelect.val('');
        }
    }

    // Filtros de categoría, almacén y estante
    $('#inventario-categoria').on('change', function() {
        table.page('first').draw();
    });

    $('#inventario-almacen').on('change', function() {
        sincronizarEstantesFiltro();
        table.page('first').draw();
    });

    $('#inventario-estante').on('change', function() {
        table.page('first').draw();
    });

    // Limpiar todos los filtros (búsqueda, categoría, almacén y estante)
    $('#btn-limpiar-filtros').on('click', function(e) {
        e.preventDefault();
        $('#inventario-busqueda').val('');
        $('#inventario-busqueda').closest('.sfb-search-group').find('.sbm-search-clear').addClass('d-none');
        $('#inventario-categoria').val('');
        $('#inventario-almacen').val('');
        sincronizarEstantesFiltro();
        $('#inventario-estante').val('');
        if (table) {
            var settings = table.settings()[0];
            if (settings) {
                settings._sbmSearchQuery = '';
                settings._sbmSearchTokens = [];
                settings._sbmSearchRaw = '';
            }
            table.search('').page('first').draw();
        }
    });

    // Aplicar filtros iniciales si vinieron por GET
    sincronizarEstantesFiltro();
    if ($('#inventario-categoria').val() || $('#inventario-almacen').val() || $('#inventario-estante').val()) {
        table.draw();
    }

    // Delegated click handler for "Ver ubicación" modal populating and opening
    $(document).on('click', '.btn-ver-ubicacion', function(e) {
        e.preventDefault();
        var btn = $(this);
        $('#ubi_producto_nombre').text(btn.data('producto-nombre'));
        $('#ubi_almacen_nombre').text(btn.data('almacen-nombre'));
        $('#ubi_almacen_pk').text('#' + btn.data('almacen-pk'));
        $('#ubi_estante_codigo').text(btn.data('estante-codigo'));
        var modal = new bootstrap.Modal(document.getElementById('modalUbicacion'));
        modal.show();
    });

    // Initialize all tooltips on the page
    var tooltipTriggerList = document.querySelectorAll('[data-bs-toggle="tooltip"], .has-tooltip');
    var tooltipList = [...tooltipTriggerList].map(tooltipTriggerEl => {
        return bootstrap.Tooltip.getOrCreateInstance(tooltipTriggerEl);
    });

    // Hide tooltip when a button is clicked (to avoid lingering tooltips)
    $(document).on('click', '[data-bs-toggle="tooltip"], .has-tooltip', function() {
        var tooltip = bootstrap.Tooltip.getInstance(this);
        if (tooltip) {
            tooltip.hide();
        }
    });
});
