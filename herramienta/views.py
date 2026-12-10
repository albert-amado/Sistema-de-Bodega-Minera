from django.contrib import messages
from django.core.exceptions import ValidationError
from django.db import IntegrityError
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.views.generic import DetailView, ListView

from almacen.models import Almacen, Estante
from common.mixins import AdminRequeridoMixin
from usuario.decorators import admin_required, es_administrador_valido
from usuario.models import Usuario

from .models import (
    CategoriaHerramienta,
    DetalleTraslado,
    Herramienta,
    Proveedor,
    Traslado,
)


def _extraer_mensaje_error(exc, default='No se pudo guardar el registro por un error de validación.'):
    if isinstance(exc, ValidationError):
        if hasattr(exc, 'message_dict') and exc.message_dict:
            mensajes = []
            for errs in exc.message_dict.values():
                mensajes.extend(str(e) for e in errs)
            if mensajes:
                return ' '.join(mensajes)
        if getattr(exc, 'messages', None):
            return ' '.join(str(m) for m in exc.messages)
    if isinstance(exc, IntegrityError):
        texto = str(exc).lower()
        if 'codigo_sku' in texto or 'unique' in texto or 'duplicate' in texto:
            return 'Ya existe una herramienta registrada con este código SKU.'
        return 'No se pudo guardar el registro porque viola una restricción de datos únicos.'
    return default


@admin_required
def inventario_view(request):
    """Vista principal del Inventario de Herramientas y Catálogo de Equipos."""
    herramientas = Herramienta.objects.select_related('codigo_categoria', 'codigo_suministro', 'estante', 'estante__codigo_almacen').all()
    categorias = CategoriaHerramienta.objects.all().order_by('nombre_categoria')
    almacenes = Almacen.objects.all().order_by('nombre')
    estantes = Estante.objects.select_related('codigo_almacen').all().order_by('codigo_almacen__nombre', 'codigo')
    usuarios_sistema = Usuario.objects.all()
    es_admin = es_administrador_valido(request)

    error_producto = None
    error_categoria = None
    form_modal_errors = False
    modal_categoria_errors = False
    post_sku = ''
    post_nombre = ''
    post_categoria = ''
    post_stock = '1'
    post_descripcion = ''
    post_cat_nombre = ''
    post_cat_descripcion = ''

    if request.method == 'POST':
        # SEGURIDAD BACKEND: Evitar manipulación de DevTools por usuarios sin privilegios
        if not es_admin:
            messages.error(request, 'No tienes permisos de administrador para realizar modificaciones en el inventario.')
            return redirect('inventario')

        accion = request.POST.get('accion')

        if accion == 'crear_producto':
            sku = request.POST.get('codigo_sku', '').strip()
            nombre = request.POST.get('nombre', '').strip()
            cat_id = request.POST.get('categoria', '').strip()
            descripcion = request.POST.get('descripcion', '').strip()
            estante_id = request.POST.get('estante', '').strip()
            stock_raw = request.POST.get('stock', '1').strip()

            post_sku = sku
            post_nombre = nombre
            post_categoria = cat_id
            post_stock = stock_raw or '1'
            post_descripcion = descripcion

            if not nombre:
                error_producto = 'El nombre de la herramienta es obligatorio.'
            else:
                try:
                    stock_int = int(stock_raw)
                    if stock_int < 0 or stock_int > 10000:
                        error_producto = 'El stock debe estar entre 0 y 10,000 unidades.'
                except ValueError:
                    error_producto = 'El stock inicial debe ser un número entero válido.'

            if not error_producto and sku and Herramienta.objects.filter(codigo_sku__iexact=sku).exists():
                error_producto = f"Ya existe una herramienta con el código SKU '{sku}'."

            if not error_producto:
                cat = CategoriaHerramienta.objects.filter(pk=cat_id).first() if cat_id else None
                estante = Estante.objects.filter(pk=estante_id).first() if estante_id else None
                try:
                    Herramienta.objects.create(
                        codigo_sku=sku or None,
                        nombre_herramienta=nombre,
                        codigo_categoria=cat,
                        descripcion=descripcion,
                        disponibilidad=str(stock_int),
                        estante=estante,
                    )
                    messages.success(request, f"Herramienta '{nombre}' registrada con éxito en inventario.")
                    return redirect('inventario')
                except (ValidationError, IntegrityError) as exc:
                    error_producto = _extraer_mensaje_error(exc)

            if error_producto:
                messages.error(request, error_producto)
                request.session['inv_modal_estado'] = {
                    'tipo': 'producto',
                    'error': error_producto,
                    'post_sku': post_sku,
                    'post_nombre': post_nombre,
                    'post_categoria': post_categoria,
                    'post_stock': post_stock,
                    'post_descripcion': post_descripcion,
                }
                return redirect('inventario')

        elif accion == 'editar_producto':
            pk = request.POST.get('producto_id')
            herramienta = get_object_or_404(Herramienta, pk=pk)
            nombre = request.POST.get('nombre', '').strip()
            if nombre:
                herramienta.nombre_herramienta = nombre
            sku_nuevo = request.POST.get('codigo_sku', '').strip()
            herramienta.codigo_sku = sku_nuevo or None
            herramienta.descripcion = request.POST.get('descripcion', herramienta.descripcion)
            cat_id = request.POST.get('categoria')
            if cat_id:
                herramienta.codigo_categoria = CategoriaHerramienta.objects.filter(pk=cat_id).first()
            else:
                herramienta.codigo_categoria = None

            estante_id = request.POST.get('estante')
            if estante_id:
                herramienta.estante = Estante.objects.filter(pk=estante_id).first()
            else:
                herramienta.estante = None

            stock_val = request.POST.get('stock')
            if stock_val is not None and str(stock_val).strip():
                try:
                    stock_int = int(str(stock_val).strip())
                    if stock_int < 0 or stock_int > 10000:
                        messages.error(request, 'El stock debe estar entre 0 y 10,000 unidades.')
                        return redirect('inventario')
                    herramienta.stock_disponible = stock_int
                except ValueError:
                    messages.error(request, 'El stock debe ser un número entero válido sin letras ni símbolos.')
                    return redirect('inventario')
            try:
                herramienta.save()
                messages.success(request, f"Herramienta '{herramienta.nombre_herramienta}' actualizada.")
            except (ValidationError, IntegrityError) as exc:
                messages.error(request, _extraer_mensaje_error(exc))
            return redirect('inventario')

        elif accion == 'crear_categoria':
            cat_nombre = request.POST.get('cat_nombre', '').strip()
            cat_desc = request.POST.get('cat_descripcion', '').strip()
            post_cat_nombre = cat_nombre
            post_cat_descripcion = cat_desc
            post_sku = request.POST.get('codigo_sku', '').strip()
            post_nombre = request.POST.get('nombre', '').strip()
            post_descripcion = request.POST.get('descripcion', '').strip()
            post_stock = request.POST.get('stock', '1').strip() or '1'

            if not cat_nombre:
                error_categoria = 'El nombre de la categoría es obligatorio.'
            elif CategoriaHerramienta.objects.filter(nombre_categoria__iexact=cat_nombre).exists():
                error_categoria = f"Ya existe una categoría llamada '{cat_nombre}'."
            else:
                try:
                    CategoriaHerramienta.objects.create(
                        nombre_categoria=cat_nombre,
                        tipo_herramienta="General",
                        descripcion=cat_desc,
                    )
                    messages.success(request, f"Categoría '{cat_nombre}' creada con éxito.")
                    return redirect('inventario')
                except (ValidationError, IntegrityError) as exc:
                    error_categoria = _extraer_mensaje_error(exc)

            if error_categoria:
                messages.error(request, error_categoria)
                request.session['inv_modal_estado'] = {
                    'tipo': 'categoria',
                    'error': error_categoria,
                    'post_sku': post_sku,
                    'post_nombre': post_nombre,
                    'post_stock': post_stock,
                    'post_descripcion': post_descripcion,
                    'post_cat_nombre': post_cat_nombre,
                    'post_cat_descripcion': post_cat_descripcion,
                }
                return redirect('inventario')

    # Restaurar estado del modal tras un error (patrón POST/Redirect/GET)
    estado = request.session.pop('inv_modal_estado', None)
    if estado:
        post_sku = estado.get('post_sku', '')
        post_nombre = estado.get('post_nombre', '')
        post_categoria = estado.get('post_categoria', '')
        post_stock = estado.get('post_stock', '1')
        post_descripcion = estado.get('post_descripcion', '')
        post_cat_nombre = estado.get('post_cat_nombre', '')
        post_cat_descripcion = estado.get('post_cat_descripcion', '')
        if estado.get('tipo') == 'categoria':
            error_categoria = estado.get('error')
            modal_categoria_errors = True
        else:
            error_producto = estado.get('error')
            form_modal_errors = True

    herramientas_list = list(herramientas)
    total_productos = len(herramientas_list)
    total_stock = sum(h.stock_disponible for h in herramientas_list)
    sin_stock = sum(1 for h in herramientas_list if h.stock_disponible == 0)
    stock_bajo = sum(1 for h in herramientas_list if 0 < h.stock_disponible <= 5)

    context = {
        'productos': herramientas_list,
        'categorias': categorias,
        'almacenes': almacenes,
        'estantes': estantes,
        'usuarios_sistema': usuarios_sistema,
        'total': total_productos,
        'kpi_total_productos': total_productos,
        'kpi_total_stock': total_stock,
        'kpi_sin_stock': sin_stock,
        'kpi_stock_bajo': stock_bajo,
        'error_producto': error_producto,
        'error_categoria': error_categoria,
        'form_modal_errors': form_modal_errors,
        'modal_categoria_errors': modal_categoria_errors,
        'post_sku': post_sku,
        'post_nombre': post_nombre,
        'post_categoria': post_categoria,
        'post_stock': post_stock,
        'post_descripcion': post_descripcion,
        'post_cat_nombre': post_cat_nombre,
        'post_cat_descripcion': post_cat_descripcion,
    }
    return render(request, 'inventario.html', context)


class HerramientaListView(AdminRequeridoMixin, ListView):
    model = Herramienta
    template_name = "herramienta/herramienta_list.html"
    context_object_name = "herramientas"


class HerramientaDetailView(AdminRequeridoMixin, DetailView):
    model = Herramienta
    template_name = "herramienta/herramienta_detail.html"
    context_object_name = "herramienta"


class CategoriaHerramientaListView(AdminRequeridoMixin, ListView):
    model = CategoriaHerramienta
    template_name = "herramienta/categoria_list.html"
    context_object_name = "categorias"


class CategoriaHerramientaDetailView(AdminRequeridoMixin, DetailView):
    model = CategoriaHerramienta
    template_name = "herramienta/categoria_detail.html"
    context_object_name = "categoria"


class TrasladoListView(AdminRequeridoMixin, ListView):
    model = Traslado
    template_name = "herramienta/traslado_list.html"
    context_object_name = "traslados"


class TrasladoDetailView(AdminRequeridoMixin, DetailView):
    model = Traslado
    template_name = "herramienta/traslado_detail.html"
    context_object_name = "traslado"


class DetalleTrasladoListView(AdminRequeridoMixin, ListView):
    model = DetalleTraslado
    template_name = "herramienta/detalle_traslado_list.html"
    context_object_name = "detalles_traslado"


class DetalleTrasladoDetailView(AdminRequeridoMixin, DetailView):
    model = DetalleTraslado
    template_name = "herramienta/detalle_traslado_detail.html"
    context_object_name = "detalle_traslado"

from django.urls import reverse_lazy
from django.views.generic.edit import CreateView


class ProveedorListView(AdminRequeridoMixin, ListView):
    model = Proveedor
    template_name = "proveedores.html"
    context_object_name = "proveedores"

class ProveedorCreateView(AdminRequeridoMixin, CreateView):
    model = Proveedor
    template_name = "proveedores.html"
    fields = ['nit_proveedor', 'telefono_contacto', 'correo_proveedor', 'descripcion']
    success_url = reverse_lazy('herramienta:proveedor_list')

    def form_valid(self, form):
        messages.success(self.request, "Proveedor registrado con éxito.")
        return super().form_valid(form)


@admin_required
def api_estantes(request):
    """
    Devuelve los estantes de un almacén específico en formato JSON.
    Usado por el dropdown encadenado almacén → estante.
    Espera ?almacen_id=<id> como query param.
    """
    almacen_id = request.GET.get('almacen_id')

    if not almacen_id:
        return JsonResponse({'error': 'almacen_id es requerido'}, status=400)

    estantes = Estante.objects.filter(
        codigo_almacen_id=almacen_id
    ).select_related('codigo_almacen').order_by('codigo')

    data = [
        {
            'id': estante.pk,
            'codigo': estante.codigo,
            'ubicacion': f"AL{estante.codigo_almacen_id}-ES{estante.pk}",
        }
        for estante in estantes
    ]

    return JsonResponse({'estantes': data})