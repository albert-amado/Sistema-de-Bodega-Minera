/* ═══════════════════════════════════════════
   static/js/tables/almacenamiento_table.js
   DataTable configuration and custom filters for Almacenamiento (Almacenes & Estantes)
   ═══════════════════════════════════════════ */

// Custom filters for Almacenes & Estantes (compatible with search, pagination & export)
$.fn.dataTable.ext.search.push(function (settings, data, dataIndex) {
  var tableId = settings.nTable.id;
  var row = settings.aoData[dataIndex].nTr;
  if (!row) return true;

  if (tableId === 'almacenes-table') {
    var selectedUbi = $('#almacenes-filtro-ubicacion').val() || '';
    var selectedEst = $('#almacenes-filtro-estantes').val() || '';

    if (selectedUbi) {
      var rowUbi = ($(row).attr('data-alm-ubicacion') || '').trim();
      if (selectedUbi === '__sin_ubicacion__') {
        if (rowUbi !== '') return false;
      } else if (rowUbi.toLowerCase() !== selectedUbi.toLowerCase()) {
        return false;
      }
    }

    if (selectedEst) {
      var estCount = parseInt($(row).attr('data-alm-estantes-count') || '0', 10);
      if (selectedEst === '0' && estCount !== 0) return false;
      if (selectedEst === '1+' && estCount < 1) return false;
      if (selectedEst === '3+' && estCount < 3) return false;
    }

    return true;
  }

  if (tableId === 'estantes-table') {
    var selectedAlm = $('#estantes-filtro-almacen').val() || '';
    var selectedOcu = $('#estantes-filtro-ocupacion').val() || '';

    if (selectedAlm) {
      var rowAlmId = String($(row).attr('data-est-almacen-id') || '');
      if (rowAlmId !== String(selectedAlm)) return false;
    }

    if (selectedOcu) {
      var herrCount = parseInt($(row).attr('data-est-herramientas-count') || '0', 10);
      if (selectedOcu === '0' && herrCount !== 0) return false;
      if (selectedOcu === '1+' && herrCount < 1) return false;
      if (selectedOcu === '5+' && herrCount < 5) return false;
    }

    return true;
  }

  return true;
});

$(document).ready(function () {
  if ($('#almacenes-table').length) {
    var almTable = window.initSBMDataTable('#almacenes-table', {
      modulo: 'almacenamiento',
      searchPlaceholder: 'Buscar almacén por nombre, ubicación…',
      order: [[0, 'asc']], // ID ascendente
      columnDefs: [
        { orderable: false, targets: [2, 5] } // Ubicación y Acciones no ordenables
      ],
      pageLength: 10
    });

    $('#almacenes-filtro-ubicacion, #almacenes-filtro-estantes').on('change', function () {
      if (almTable) almTable.page('first').draw();
    });

    $('#btn-limpiar-almacenes').on('click', function (e) {
      e.preventDefault();
      $('#almacenes-busqueda').val('');
      $('#almacenes-busqueda').closest('.sfb-search-group').find('.sbm-search-clear').addClass('d-none');
      $('#almacenes-filtro-ubicacion').val('');
      $('#almacenes-filtro-estantes').val('');
      if (almTable) {
        var almSettings = almTable.settings()[0];
        if (almSettings) {
          almSettings._sbmSearchQuery = '';
          almSettings._sbmSearchTokens = [];
          almSettings._sbmSearchRaw = '';
        }
        almTable.search('').page('first').draw();
      }
    });
  }

  if ($('#estantes-table').length) {
    var estTable = window.initSBMDataTable('#estantes-table', {
      modulo: 'almacenamiento',
      searchPlaceholder: 'Buscar estante por código, almacén…',
      order: [[0, 'asc']],
      columnDefs: [
        { orderable: false, targets: [3, 5] } // Dimensiones y Acciones no ordenables
      ],
      pageLength: 10
    });

    $('#estantes-filtro-almacen, #estantes-filtro-ocupacion').on('change', function () {
      if (estTable) estTable.page('first').draw();
    });

    $('#btn-limpiar-estantes').on('click', function (e) {
      e.preventDefault();
      $('#estantes-busqueda').val('');
      $('#estantes-busqueda').closest('.sfb-search-group').find('.sbm-search-clear').addClass('d-none');
      $('#estantes-filtro-almacen').val('');
      $('#estantes-filtro-ocupacion').val('');
      if (estTable) {
        var estSettings = estTable.settings()[0];
        if (estSettings) {
          estSettings._sbmSearchQuery = '';
          estSettings._sbmSearchTokens = [];
          estSettings._sbmSearchRaw = '';
        }
        estTable.search('').page('first').draw();
      }
    });
  }

  if ($('#detalle-almacen-table').length) {
    window.initSBMDataTable('#detalle-almacen-table', {
      modulo: 'almacenamiento',
      searchPlaceholder: 'Buscar estante o ubicación…',
      order: [[0, 'asc']],
      columnDefs: [
        { orderable: false, targets: [2, 4] } // Dimensiones y Acciones no ordenables
      ],
      pageLength: 10
    });
  }
});
