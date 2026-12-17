import json

from django.contrib import messages
from django.db import transaction
from django.db.models import Q
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone

from common.mixins import sesion_requerida
from herramienta.models import Herramienta
from usuario.decorators import admin_required
from usuario.models import Usuario

from .forms import (
    EditarPrestamoObservacionesForm,
)
from .models import (
    DetallePrestamo,
    DevolucionHerramienta,
    EstadoPrestamo,
    Prestamo,
)


def notificaciones_json(request):
    """Endpoint para obtener notificaciones en JSON basadas en la base de datos."""
    from usuario.decorators import es_administrador_valido

    doc = request.session.get('usuario_documento')
    if not doc and not (request.user.is_authenticated and (request.user.is_superuser or request.user.is_staff)):
        return JsonResponse({'error': 'Debes iniciar sesión para acceder.'}, status=401)
    es_admin = es_administrador_valido(request)

    items = []

    if es_admin:
        # 1. Préstamos pendientes de entrega / aprobación
        pendientes = (
            Prestamo.objects.filter(estado__in=['PENDIENTE', 'pendiente'])
            .select_related('documento')
            .order_by('-fecha', '-codigo_prestamo')[:4]
        )
        for p in pendientes:
            u_nom = p.usuario.nombre_completo if p.usuario else 'Sin asignar'
            items.append({
                'titulo': f'Préstamo #{p.codigo_prestamo} pendiente',
                'desc': f'Solicitado por {u_nom} · Ficha {p.ficha or "N/A"}',
                'icono': 'tools',
                'color': '#d97706',
                'tipo': 'proximo',
                'url': reverse('prestamo'),
            })

        # 2. Préstamos cancelados o vencidos
        vencidos = (
            Prestamo.objects.filter(estado__in=['CANCELADO', 'cancelado', 'vencido'])
            .select_related('documento')
            .order_by('-fecha', '-codigo_prestamo')[:3]
        )
        for p in vencidos:
            u_nom = p.usuario.nombre_completo if p.usuario else 'Sin asignar'
            items.append({
                'titulo': f'Préstamo #{p.codigo_prestamo} cancelado/vencido',
                'desc': f'{u_nom} · Registrado el {p.fecha.strftime("%d/%m/%Y") if p.fecha else "N/A"}',
                'icono': 'alarm',
                'color': '#dc2626',
                'tipo': 'vencido',
                'url': reverse('prestamo'),
            })

        # 3. Herramientas sin disponibilidad
        sin_stock = Herramienta.objects.filter(Q(disponibilidad='No disponible') | Q(disponibilidad='0'))[:3]
        for h in sin_stock:
            items.append({
                'titulo': f'Sin disponibilidad: {h.nombre_herramienta}',
                'desc': f'Estado actual: {h.estado or "Agotado"}',
                'icono': 'box-seam',
                'color': '#dc2626',
                'tipo': 'stock_bajo',
                'url': reverse('inventario'),
            })

        # 4. Devoluciones recientes registradas
        devoluciones = (
            DevolucionHerramienta.objects.select_related('codigo_prestamo__documento')
            .order_by('-fecha', '-codigo_devolucion')[:3]
        )
        for d in devoluciones:
            items.append({
                'titulo': f'Devolución #{d.codigo_devolucion} registrada',
                'desc': f'Préstamo #{d.codigo_prestamo_id} devuelto',
                'icono': 'arrow-counterclockwise',
                'color': '#094D92',
                'tipo': 'devolucion',
                'url': reverse('devoluciones'),
            })
    else:
        # Usuario regular
        if doc:
            usuario_prestamos = Prestamo.objects.filter(documento_id=doc)

            # Préstamos activos o pendientes
            for p in usuario_prestamos.filter(estado__in=['ENTREGADO', 'PARCIAL', 'activo', 'parcial']).order_by('-fecha')[:3]:
                items.append({
                    'titulo': f'Préstamo #{p.codigo_prestamo} activo',
                    'desc': f'Fecha: {p.fecha.strftime("%d/%m/%Y") if p.fecha else "N/A"}',
                    'icono': 'tools',
                    'color': '#0284c7',
                    'tipo': 'activo',
                    'url': reverse('prestamo_usuario'),
                })

            for p in usuario_prestamos.filter(estado__in=['CANCELADO', 'cancelado', 'vencido']).order_by('-fecha')[:2]:
                items.append({
                    'titulo': f'Préstamo #{p.codigo_prestamo} requiere atención',
                    'desc': 'Préstamo marcado como cancelado o vencido.',
                    'icono': 'alarm',
                    'color': '#dc2626',
                    'tipo': 'vencido',
                    'url': reverse('prestamo_usuario'),
                })

            for d in DevolucionHerramienta.objects.filter(codigo_prestamo__documento=doc).order_by('-fecha')[:2]:
                items.append({
                    'titulo': f'Devolución #{d.codigo_devolucion} registrada',
                    'desc': f'Préstamo #{d.codigo_prestamo_id} devuelto',
                    'icono': 'arrow-counterclockwise',
                    'color': '#094D92',
                    'tipo': 'devolucion',
                    'url': reverse('prestamo_usuario'),
                })

    return JsonResponse({'items': items})


def _aprobar_y_descontar_stock(request, prestamo_pk):
    """Aprueba un préstamo PENDIENTE, valida y descuenta el stock total por herramienta en inventario."""
    with transaction.atomic():
        prestamo = get_object_or_404(
            Prestamo.objects.select_for_update(),
            pk=prestamo_pk,
        )

        if (prestamo.estado or "").upper() != EstadoPrestamo.PENDIENTE:
            messages.warning(
                request,
                f"El préstamo #{prestamo.pk} ya fue procesado (estado actual: {prestamo.get_estado_display()}).",
            )
            return False

        # Acumular cantidades por herramienta para manejar correctamente múltiples detalles de la misma herramienta
        cantidades_por_herramienta = {}
        for detalle in prestamo.detalles.select_related("codigo_herramienta"):
            if detalle.codigo_herramienta_id:
                cantidades_por_herramienta[detalle.codigo_herramienta_id] = (
                    cantidades_por_herramienta.get(detalle.codigo_herramienta_id, 0)
                    + detalle.cantidad
                )

        if not cantidades_por_herramienta:
            messages.error(request, f"El préstamo #{prestamo.pk} no tiene herramientas asociadas para entregar.")
            return False

        herramientas_map = {
            h.pk: h
            for h in Herramienta.objects.select_for_update().filter(
                pk__in=cantidades_por_herramienta.keys()
            )
        }

        # Validar stock disponible total antes de descontar
        for h_id, cant_total in cantidades_por_herramienta.items():
            h = herramientas_map.get(h_id)
            if h is None:
                messages.error(request, "Una de las herramientas solicitadas ya no existe en el inventario.")
                return False
            if h.stock_disponible < cant_total:
                messages.error(
                    request,
                    f"Stock insuficiente para {h.nombre}. Solicitado: {cant_total}, disponible en inventario: {h.stock_disponible}.",
                )
                return False

        # Descontar del stock principal en inventario (campo disponibilidad)
        for h_id, cant_total in cantidades_por_herramienta.items():
            h = herramientas_map[h_id]
            h.stock_disponible = max(0, h.stock_disponible - cant_total)
            h.save(update_fields=["disponibilidad"])

        prestamo.estado = EstadoPrestamo.ENTREGADO
        prestamo.save(update_fields=["estado"])
        messages.success(
            request,
            f"Préstamo #{prestamo.pk} aprobado y entregado con éxito. Stock actualizado en inventario.",
        )
        return True


@sesion_requerida
def prestamo_lista(request):
    """Vista principal para la gestión de préstamos (Admin)."""
    from usuario.decorators import es_administrador_valido

    if not es_administrador_valido(request):
        messages.error(request, 'No tienes permisos para acceder a esta sección.')
        return redirect('prestamo_usuario')

    # Manejar acciones POST enviadas directamente a la ruta 'prestamo'
    if request.method == "POST":
        accion = request.POST.get("accion", "")

        if accion in ("aprobar_pendiente_modal", "aprobar"):
            pk = request.POST.get("prestamo_pk") or request.POST.get("pk")
            _aprobar_y_descontar_stock(request, pk)
            return redirect("prestamo")

        elif accion in ("rechazar_pendiente", "rechazar"):
            pk = request.POST.get("prestamo_pk") or request.POST.get("pk")
            motivo = request.POST.get("motivo_rechazo", "").strip()
            prestamo = get_object_or_404(Prestamo, pk=pk)

            prestamo.estado = EstadoPrestamo.CANCELADO
            if motivo:
                prestamo.observaciones = (prestamo.observaciones or "") + f" | Cancelado: {motivo}"
            prestamo.save()
            messages.warning(request, f"Préstamo #{prestamo.pk} rechazado.")
            return redirect("prestamo")

        elif accion == "editar":
            pk = request.POST.get("prestamo_pk") or request.POST.get("pk")
            observaciones = request.POST.get("observaciones", "").strip()
            prestamo = get_object_or_404(Prestamo, pk=pk)
            prestamo.observaciones = observaciones
            prestamo.save()
            messages.success(request, f"Préstamo #{prestamo.pk} actualizado correctamente.")
            return redirect("prestamo")

        elif not accion or accion == "crear_prestamo":
            # Wizard creación de préstamo desde admin
            return crear_prestamo(request)

    prestamos_qs = (
        Prestamo.objects.prefetch_related(
            "detalles__codigo_herramienta", "devoluciones"
        )
        .select_related("documento")
        .order_by("-pk")
    )

    estado_filtro = request.GET.get("estado")
    if estado_filtro:
        prestamos_qs = prestamos_qs.filter(estado=estado_filtro)

    total_prestamos = Prestamo.objects.count()
    activos = Prestamo.objects.filter(estado=EstadoPrestamo.ENTREGADO).count()
    pendientes = Prestamo.objects.filter(estado=EstadoPrestamo.PENDIENTE).count()
    devueltos = Prestamo.objects.filter(estado=EstadoPrestamo.DEVUELTO).count()
    parciales = Prestamo.objects.filter(estado=EstadoPrestamo.PARCIAL).count()
    cancelados = Prestamo.objects.filter(estado=EstadoPrestamo.CANCELADO).count()

    herramientas_qs = Herramienta.objects.all()
    usuarios_qs = Usuario.objects.all()

    herramientas_json = [
        {
            "pk": h.pk,
            "codigo": h.codigo,
            "nombre": h.nombre,
            "stock_disponible": h.stock_disponible,
        }
        for h in herramientas_qs
    ]

    usuarios_json = [
        {
            "pk": u.pk,
            "username": u.documento,
            "nombre_completo": u.nombre_completo or u.documento,
            "documento": u.documento,
        }
        for u in usuarios_qs
    ]

    doc_sesion = request.session.get('usuario_documento')
    usuario_actual = Usuario.objects.filter(documento=doc_sesion).first() if doc_sesion else None

    context = {
        "all_prestamos": prestamos_qs,
        "prestamos": prestamos_qs,
        "total_prestamos": total_prestamos,
        "activos": activos,
        "pendientes": pendientes,
        "devueltos": devueltos,
        "parciales": parciales,
        "cancelados": cancelados,
        "prestamos_activos": activos,
        "prestamos_pendientes": pendientes,
        "prestamos_devueltos": devueltos,
        "prestamos_parciales": parciales,
        "prestamos_cancelados": cancelados,
        "herramientas_disponibles": herramientas_qs,
        "productos_disponibles": herramientas_qs,
        "productos": herramientas_qs,
        "usuarios": usuarios_qs,
        "usuarios_sistema": usuarios_qs,
        "usuario": usuario_actual,
        "herramientas_json": json.dumps(herramientas_json),
        "productos_json": json.dumps(herramientas_json),
        "usuarios_json": json.dumps(usuarios_json),
    }
    return render(request, "prestamo.html", context)


@sesion_requerida
def prestamo_usuario_lista(request):
    """Vista de préstamos para la interfaz de Usuario (Aprendiz / Instructor)."""
    doc_sesion = request.session.get('usuario_documento')
    rol_sesion = (request.session.get('usuario_rol') or '').lower()

    prestamos_qs = (
        Prestamo.objects.filter(documento_id=doc_sesion)
        .prefetch_related("detalles__codigo_herramienta")
        .order_by("-pk")
    )

    total_prestamos = prestamos_qs.count()
    total_activos = prestamos_qs.filter(estado=EstadoPrestamo.ENTREGADO).count()
    vencidos_count = prestamos_qs.filter(estado=EstadoPrestamo.CANCELADO).count()
    proximos_vencer = 0

    herramientas_qs = Herramienta.objects.exclude(disponibilidad="0").exclude(disponibilidad="No disponible")
    usuario_obj = Usuario.objects.filter(documento=doc_sesion).first() if doc_sesion else None
    es_instructor = (rol_sesion == 'instructor') or (usuario_obj and getattr(usuario_obj, 'es_instructor', False))

    aprendices_qs = Usuario.objects.filter(
        Q(rol__in=['Usuario', 'Aprendiz']) | Q(rol__isnull=True)
    ).exclude(documento=doc_sesion).order_by('primer_apellido', 'primer_nombre')

    context = {
        "all_prestamos": prestamos_qs,
        "total_prestamos": total_prestamos,
        "total_activos": total_activos,
        "vencidos_count": vencidos_count,
        "proximos_vencer": proximos_vencer,
        "herramientas_disponibles": herramientas_qs,
        "productos_disponibles": herramientas_qs,
        "productos": herramientas_qs,
        "usuario": usuario_obj,
        "es_instructor": es_instructor,
        "aprendices_disponibles": aprendices_qs,
    }
    return render(request, "prestamo_usuario.html", context)


@admin_required
@transaction.atomic
def crear_prestamo(request):
    """Procesa la creación de un nuevo préstamo (Wizard Admin)."""
    if request.method == "POST":
        documento = request.POST.get("documento", "").strip()
        ficha = request.POST.get("ficha", "").strip()
        usuario_id = request.POST.get("usuario", "").strip()
        fecha_str = request.POST.get("fecha", "").strip()
        observaciones = request.POST.get("observaciones", "").strip()
        herramientas_ids = request.POST.getlist("herramienta[]")
        cantidades = request.POST.getlist("cantidad[]")

        # 1. Resolver usuario del sistema o por documento
        usuario_obj = None
        if documento:
            usuario_obj = Usuario.objects.filter(documento=documento).first()
        if not usuario_obj and usuario_id:
            usuario_obj = Usuario.objects.filter(pk=usuario_id).first()
            if usuario_obj:
                documento = usuario_obj.documento
                if not ficha and getattr(usuario_obj, 'ficha', None):
                    ficha = usuario_obj.ficha

        if not documento:
            messages.error(request, "El número de documento del solicitante es obligatorio.")
            return redirect("prestamo")

        if not ficha:
            ficha = getattr(usuario_obj, 'ficha', None) or "Sin Ficha"

        # Si el usuario no existe en la base de datos, crear registro de Aprendiz / Usuario
        if not usuario_obj:
            usuario_obj, _ = Usuario.objects.get_or_create(
                documento=documento,
                defaults={
                    'primer_nombre': 'Aprendiz',
                    'primer_apellido': 'SENA',
                    'tipo_documento': 'CC',
                    'rol': 'Usuario',
                    'ficha': ficha,
                }
            )

        items_validos = []
        for h_id, cant in zip(herramientas_ids, cantidades):
            if not h_id:
                continue
            try:
                cant_num = int(cant)
                if cant_num <= 0:
                    continue
                if cant_num > 50:
                    messages.error(request, "La cantidad no puede superar 50 unidades por herramienta.")
                    return redirect("prestamo")
                herramienta = Herramienta.objects.get(pk=h_id)
                if cant_num > herramienta.stock_disponible:
                    messages.error(request, f"Stock insuficiente para {herramienta.nombre} (disponible: {herramienta.stock_disponible}).")
                    return redirect("prestamo")
                items_validos.append((herramienta, cant_num))
            except (ValueError, Herramienta.DoesNotExist):
                continue

        if not items_validos:
            messages.error(request, "Debes seleccionar al menos una herramienta válida con cantidad mayor a 0.")
            return redirect("prestamo")

        from django.utils.dateparse import parse_date
        hoy = timezone.localdate()
        if fecha_str:
            fecha_val = parse_date(fecha_str)
            if not fecha_val:
                messages.error(request, "La fecha del préstamo no es válida.")
                return redirect("prestamo")
            if fecha_val < hoy:
                messages.error(request, "La fecha del préstamo no puede ser anterior al día presente.")
                return redirect("prestamo")
        else:
            fecha_val = hoy

        nuevo_prestamo = Prestamo.objects.create(
            documento=usuario_obj,
            fecha=fecha_val,
            ficha=ficha,
            estado=EstadoPrestamo.PENDIENTE,
            observaciones=observaciones,
        )

        for herramienta, cant_num in items_validos:
            DetallePrestamo.objects.create(
                codigo_prestamo=nuevo_prestamo,
                codigo_herramienta=herramienta,
                cantidad=cant_num,
            )

        messages.success(request, f"Préstamo #{nuevo_prestamo.pk} registrado con éxito.")
    return redirect("prestamo")


@admin_required
def aprobar_prestamo(request):
    """Aprueba una solicitud de préstamo y descuenta stock."""
    if request.method == "POST":
        pk = request.POST.get("pk") or request.POST.get("prestamo_pk")
        _aprobar_y_descontar_stock(request, pk)

    return redirect("prestamo")


@admin_required
def rechazar_prestamo(request):
    """Rechaza / Cancela una solicitud de préstamo."""
    if request.method == "POST":
        pk = request.POST.get("pk") or request.POST.get("prestamo_pk")
        motivo = request.POST.get("motivo_rechazo", "").strip()
        prestamo = get_object_or_404(Prestamo, pk=pk)

        prestamo.estado = EstadoPrestamo.CANCELADO
        if motivo:
            prestamo.observaciones = (prestamo.observaciones or "") + f" | Cancelado: {motivo}"
        prestamo.save()
        messages.warning(request, f"Préstamo #{prestamo.pk} rechazado.")

    return redirect("prestamo")


@admin_required
def devoluciones_lista(request):
    """Vista principal para la gestión de devoluciones (Admin)."""
    if request.method == "POST":
        action = request.POST.get("action")
        dev_id = request.POST.get("devolucion_id")

        if action == "aceptar" and dev_id:
            dev = get_object_or_404(DevolucionHerramienta, pk=dev_id)
            messages.success(request, f"Devolución #{dev.pk} confirmada.")
            return redirect("devoluciones")

        elif action == "rechazar" and dev_id:
            dev = get_object_or_404(DevolucionHerramienta, pk=dev_id)
            messages.warning(request, f"Devolución #{dev.pk} observada.")
            return redirect("devoluciones")

    devoluciones_qs = (
        DevolucionHerramienta.objects.select_related(
            "codigo_prestamo__documento", "codigo_recibe"
        )
        .prefetch_related("codigo_prestamo__detalles__codigo_herramienta")
        .order_by("-pk")
    )
    prestamos_activos = (
        Prestamo.objects.filter(
            estado__in=[EstadoPrestamo.ENTREGADO, EstadoPrestamo.PARCIAL]
        )
        .prefetch_related("detalles__codigo_herramienta")
        .select_related("documento")
        .order_by("-pk")
    )

    doc_sesion = request.session.get('usuario_documento')
    usuario_actual = Usuario.objects.filter(documento=doc_sesion).first() if doc_sesion else None

    context = {
        "devoluciones": devoluciones_qs,
        "prestamos_activos": prestamos_activos,
        "usuario": usuario_actual,
    }
    return render(request, "devoluciones.html", context)


@admin_required
def devolver_prestamo(request):
    """Registra la devolución de herramientas de un préstamo."""
    if request.method == "POST":
        pk = request.POST.get("pk") or request.POST.get("prestamo_id")
        if pk:
            prestamo = get_object_or_404(Prestamo, pk=pk)

            with transaction.atomic():
                for detalle in prestamo.detalles.select_related("codigo_herramienta"):
                    h = detalle.codigo_herramienta
                    if h:
                        h.stock_disponible += detalle.cantidad
                        h.save()

                devolucion_total = request.POST.get("devolucion_total") != "false"
                if devolucion_total:
                    prestamo.estado = EstadoPrestamo.DEVUELTO
                else:
                    prestamo.estado = EstadoPrestamo.PARCIAL
                prestamo.save()

                obs = (
                    request.POST.get("observaciones")
                    or request.POST.get("motivo")
                    or "Devolución registrada correctamente"
                ).strip()

                # Asignar estrictamente el usuario que recibe desde la sesión activa
                doc_sesion = request.session.get('usuario_documento')
                rec_por = Usuario.objects.filter(documento=doc_sesion).first() if doc_sesion else None

                DevolucionHerramienta.objects.create(
                    codigo_prestamo=prestamo,
                    codigo_recibe=rec_por,
                    observaciones=obs,
                )
                messages.success(
                    request,
                    f"Devolución del Préstamo #{prestamo.pk} completada exitosamente.",
                )

    referer = request.META.get("HTTP_REFERER", "")
    if "devoluciones" in referer:
        return redirect("devoluciones")
    return redirect("prestamo")


@admin_required
def editar_prestamo(request):
    """Actualiza las observaciones de un préstamo existente."""
    if request.method == "POST":
        pk = request.POST.get("pk") or request.POST.get("prestamo_pk")
        prestamo = get_object_or_404(Prestamo, pk=pk)
        form = EditarPrestamoObservacionesForm(request.POST, instance=prestamo)
        if form.is_valid():
            form.save()
            messages.success(request, f"Préstamo #{prestamo.pk} actualizado.")
        else:
            messages.error(request, "Error al actualizar el préstamo.")
    return redirect("prestamo")


@sesion_requerida
def usuario_solicitar_prestamo(request):
    """Procesa la solicitud de préstamo enviada desde el portal de usuario."""
    if request.method == "POST":
        # SEGURIDAD: El documento se toma EXCLUSIVAMENTE de la sesión activa del usuario
        doc_sesion = request.session.get('usuario_documento')
        usuario_obj = get_object_or_404(Usuario, documento=doc_sesion)

        ficha = request.POST.get("ficha", "").strip() or usuario_obj.ficha or getattr(usuario_obj, 'numero_ficha', '') or "Sin Ficha"
        observaciones = request.POST.get("observaciones", "").strip()
        herramientas_ids = request.POST.getlist("herramienta[]")
        cantidades = request.POST.getlist("cantidad[]")

        items_solicitados = []
        for h_id, cant in zip(herramientas_ids, cantidades):
            if not h_id:
                continue
            try:
                cant_num = int(cant)
                if cant_num <= 0:
                    continue
                if cant_num > 50:
                    messages.error(request, "La cantidad no puede superar 50 unidades por herramienta.")
                    return redirect("prestamo_usuario")
                herramienta = Herramienta.objects.get(pk=h_id)
                if cant_num > herramienta.stock_disponible:
                    messages.error(request, f"Stock insuficiente para {herramienta.nombre} (disponible: {herramienta.stock_disponible}).")
                    return redirect("prestamo_usuario")
                items_solicitados.append((herramienta, cant_num))
            except (ValueError, Herramienta.DoesNotExist):
                continue

        if not items_solicitados:
            messages.error(request, "Debes seleccionar al menos una herramienta válida.")
            return redirect("prestamo_usuario")

        with transaction.atomic():
            nuevo = Prestamo.objects.create(
                documento=usuario_obj,
                ficha=ficha,
                estado=EstadoPrestamo.PENDIENTE,
                observaciones=observaciones,
            )

            for herramienta, cant_num in items_solicitados:
                DetallePrestamo.objects.create(
                    codigo_prestamo=nuevo,
                    codigo_herramienta=herramienta,
                    cantidad=cant_num,
                )

        messages.success(
            request, f"Solicitud #{nuevo.pk} enviada correctamente. Espera la aprobación del administrador."
        )
    return redirect("prestamo_usuario")


@sesion_requerida
@transaction.atomic
def crear_prestamo_grupal_instructor(request):
    """
    Registra un préstamo grupal a nombre del Instructor para una cuadrilla de aprendices.
    CONDICIÓN ESTRICTA: El registro solo se consolida en el sistema al emitir e imprimir
    el comprobante físico oficial para la práctica en mina.
    """
    if request.method != "POST":
        return JsonResponse({"status": "error", "message": "Método HTTP no permitido."}, status=405)

    doc_sesion = request.session.get("usuario_documento")
    rol_sesion = (request.session.get("usuario_rol") or "").lower()

    # Resolver el instructor titular
    instructor_doc = request.POST.get("instructor_doc", "").strip() or doc_sesion
    instructor_obj = Usuario.objects.filter(documento=instructor_doc).first()

    if not instructor_obj:
        return JsonResponse({"status": "error", "message": "No se encontró el Instructor titular en el sistema."}, status=400)

    from usuario.decorators import es_administrador_valido

    es_admin = es_administrador_valido(request)
    usuario_sesion = Usuario.objects.filter(documento=doc_sesion).first() if doc_sesion else None
    es_instructor_sesion = bool(
        usuario_sesion and (
            getattr(usuario_sesion, "es_instructor", False)
            or str(usuario_sesion.rol).strip().lower() == "instructor"
        )
    )
    if not (es_admin or (es_instructor_sesion and instructor_obj.documento == doc_sesion)):
        return JsonResponse({"status": "error", "message": "Acceso no autorizado para tramitar préstamos grupales."}, status=403)

    ficha = request.POST.get("ficha", "").strip() or getattr(instructor_obj, "ficha", "") or "Sin Ficha"
    ambiente_mina = request.POST.get("ambiente_mina", "").strip()
    obs_usuario = request.POST.get("observaciones", "").strip()

    observaciones_finales = []
    if ambiente_mina:
        observaciones_finales.append(f"Ambiente/Frente: {ambiente_mina}")
    if obs_usuario:
        observaciones_finales.append(obs_usuario)
    observaciones_str = " | ".join(observaciones_finales)

    # Recoger aprendices del grupo
    aprendices_lista = []
    aprendices_raw = request.POST.get("aprendices_json", "").strip()
    if aprendices_raw:
        try:
            aprendices_lista = json.loads(aprendices_raw)
        except Exception:
            aprendices_lista = []

    if not aprendices_lista:
        docs = request.POST.getlist("aprendiz_doc[]")
        nombres = request.POST.getlist("aprendiz_nombre[]")
        fichas = request.POST.getlist("aprendiz_ficha[]")
        for i in range(len(docs)):
            d = docs[i].strip() if i < len(docs) else ""
            n = nombres[i].strip() if i < len(nombres) else ""
            f = fichas[i].strip() if i < len(fichas) else ficha
            if d or n:
                aprendices_lista.append({
                    "documento": d or "—",
                    "nombre": n or "Aprendiz",
                    "ficha": f or ficha,
                })

    if not aprendices_lista:
        return JsonResponse({
            "status": "error",
            "message": "Debes agregar al menos un aprendiz en la cuadrilla asignada."
        }, status=400)

    # Validar herramientas seleccionadas
    herramientas_ids = request.POST.getlist("herramienta[]")
    cantidades = request.POST.getlist("cantidad[]")

    items_validos = []
    for h_id, cant in zip(herramientas_ids, cantidades):
        if not h_id:
            continue
        try:
            cant_num = int(cant)
            if cant_num <= 0:
                continue
            if cant_num > 50:
                return JsonResponse({"status": "error", "message": "La cantidad no puede exceder 50 unidades por equipo."}, status=400)
            herramienta = Herramienta.objects.get(pk=h_id)
            if cant_num > herramienta.stock_disponible:
                return JsonResponse({
                    "status": "error",
                    "message": f"Stock insuficiente para {herramienta.nombre}. Disponibles: {herramienta.stock_disponible}"
                }, status=400)
            items_validos.append((herramienta, cant_num))
        except (ValueError, Herramienta.DoesNotExist):
            continue

    if not items_validos:
        return JsonResponse({
            "status": "error",
            "message": "Debes seleccionar al menos una herramienta válida con cantidad mayor a 0."
        }, status=400)

    # Estado del préstamo
    estado_prestamo = EstadoPrestamo.ENTREGADO if es_admin else EstadoPrestamo.PENDIENTE
    aprendices_json_str = json.dumps(aprendices_lista, ensure_ascii=False)

    nuevo_prestamo = Prestamo.objects.create(
        documento=instructor_obj,
        fecha=timezone.now().date(),
        ficha=ficha,
        estado=estado_prestamo,
        observaciones=observaciones_str,
        es_grupal_instructor=True,
        aprendices_grupo=aprendices_json_str,
    )

    for herramienta, cant_num in items_validos:
        DetallePrestamo.objects.create(
            codigo_prestamo=nuevo_prestamo,
            codigo_herramienta=herramienta,
            cantidad=cant_num,
        )
        if estado_prestamo == EstadoPrestamo.ENTREGADO:
            herramienta.stock_disponible = max(0, herramienta.stock_disponible - cant_num)
            herramienta.save()

    comprobante_url = reverse("comprobante_prestamo", args=[nuevo_prestamo.pk])

    return JsonResponse({
        "status": "ok",
        "codigo_prestamo": nuevo_prestamo.pk,
        "comprobante_url": f"{comprobante_url}?auto_print=1",
        "message": f"Préstamo #{nuevo_prestamo.pk} a nombre del Instructor {instructor_obj.nombre_completo} guardado exitosamente tras emitir el comprobante impreso."
    })


@sesion_requerida
def comprobante_prestamo(request, prestamo_id):
    """
    Genera la hoja oficial imprimible (comprobante de entrega / vale de préstamo)
    con formato institucional SENA Centro Minero para prácticas formativas.
    """
    from usuario.decorators import es_administrador_valido

    prestamo = get_object_or_404(
        Prestamo.objects.select_related("documento").prefetch_related("detalles__codigo_herramienta"),
        pk=prestamo_id,
    )

    doc_sesion = request.session.get("usuario_documento")
    if not es_administrador_valido(request) and prestamo.documento_id != doc_sesion:
        messages.error(request, "No tienes permisos para ver este comprobante.")
        return redirect("pagina_principal")

    auto_print = request.GET.get("auto_print") == "1"

    context = {
        "prestamo": prestamo,
        "detalles": prestamo.detalles.all(),
        "aprendices": prestamo.lista_aprendices,
        "auto_print": auto_print,
        "fecha_emision": timezone.now(),
        "usuario_sesion": request.session.get("usuario_nombre"),
    }
    return render(request, "comprobante_prestamo.html", context)
