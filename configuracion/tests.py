from django.contrib.auth.hashers import check_password, make_password
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client, TestCase
from django.urls import reverse

from herramienta.models import Herramienta
from usuario.models import Usuario

from .excel_backup import exportar_backup_excel, importar_backup_excel
from .manager import ConfigurationManager
from .schemas import DatabaseTarget
from .sql_backup import exportar_backup_sql, importar_backup_sql


class ConfiguracionModuleTests(TestCase):
    """Pruebas unitarias para el módulo de configuración y conmutador de base de datos."""

    def setUp(self):
        self.client = Client()
        self.admin = Usuario.objects.create(
            documento="999888777",
            primer_nombre="Admin",
            primer_apellido="Root",
            tipo_documento="CC",
            rol="Administrador",
        )
        self.usuario = Usuario.objects.create(
            documento="111222333",
            primer_nombre="User",
            primer_apellido="Normal",
            tipo_documento="CC",
            rol="Usuario",
        )
        self.mgr = ConfigurationManager()

    def test_unauthenticated_user_cannot_access_config(self):
        """Verifica que usuarios anónimos o estándar no puedan acceder al panel de configuración."""
        # Anónimo
        response = self.client.get(reverse("configuracion:panel"))
        self.assertRedirects(response, reverse("login"))

        # Usuario normal
        session = self.client.session
        session["usuario_documento"] = self.usuario.numero_documento
        session["usuario_rol"] = self.usuario.rol
        session.save()

        response = self.client.get(reverse("configuracion:panel"))
        self.assertRedirects(response, reverse("pagina_principal"))

    def test_admin_can_access_config(self):
        """Verifica que un administrador pueda ingresar al panel de configuración."""
        session = self.client.session
        session["usuario_documento"] = self.admin.numero_documento
        session["usuario_rol"] = self.admin.rol
        session.save()

        response = self.client.get(reverse("configuracion:panel"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Configuración del Sistema")

    def test_export_json_masks_passwords_by_default(self):
        """Verifica que la exportación de configuración enmascare contraseñas por defecto."""
        self.mgr.config.cloud_db.password = "SuperSecretDbPassword123"
        export_text = self.mgr.export_json(include_passwords=False)
        self.assertNotIn("SuperSecretDbPassword123", export_text)
        self.assertIn("********", export_text)

    def test_switch_target_local_valid(self):
        """Verifica que el cambio al perfil local funcione correctamente."""
        ok, msg = self.mgr.switch_target(DatabaseTarget.LOCAL, test_first=False)
        self.assertTrue(ok)
        self.assertEqual(self.mgr.config.active_target, DatabaseTarget.LOCAL)

    def test_backup_y_restauracion_exacta_no_mantiene_cambios_posteriores(self):
        """
        Toma una copia de seguridad, luego crea y modifica herramientas, y al restaurar
        la copia verifica que los cambios posteriores NO se mantengan.
        """
        self.admin.password = make_password("ClaveSegura#2026")
        self.admin.save(update_fields=["password"])

        Herramienta.objects.create(
            codigo_sku="HER-ANTES-01",
            nombre_herramienta="Taladro Original",
            disponibilidad="5",
        )

        xlsx_bytes, filename = exportar_backup_excel(guardar_en_disco=False)
        self.assertTrue(filename.endswith(".xlsx"))
        self.assertGreater(len(xlsx_bytes), 500)

        # Cambios posteriores a la copia de seguridad
        Herramienta.objects.create(
            codigo_sku="HER-DESPUES-99",
            nombre_herramienta="Herramienta Posterior",
            disponibilidad="12",
        )
        Herramienta.objects.filter(codigo_sku="HER-ANTES-01").update(disponibilidad="99")

        session = self.client.session
        session["usuario_documento"] = self.admin.numero_documento
        session["usuario_rol"] = self.admin.rol
        session.save()

        archivo = SimpleUploadedFile(
            filename,
            xlsx_bytes,
            content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        )
        response = self.client.post(
            reverse("configuracion:panel"),
            {"accion": "importar_backup_excel", "archivo_excel": archivo},
            follow=True,
        )
        self.assertEqual(response.status_code, 200)
        self.assertFalse(Herramienta.objects.filter(codigo_sku="HER-DESPUES-99").exists())
        restaurada = Herramienta.objects.get(codigo_sku="HER-ANTES-01")
        self.assertEqual(restaurada.disponibilidad, "5")

        admin_restaurado = Usuario.objects.get(documento=self.admin.documento)
        self.assertTrue(check_password("ClaveSegura#2026", admin_restaurado.password))

    def test_importar_archivo_excel_invalido_lanza_error_controlado(self):
        """Verifica que importar un archivo que no corresponde a un backup falle de forma controlada."""
        with self.assertRaises(Exception):
            importar_backup_excel(b"not-a-valid-xlsx")

    def test_backup_sql_cifrado_y_restauracion_exacta(self):
        """
        Verifica generación SQL cifrada (.sql.enc), integridad frente a alteraciones,
        y restauración exacta sin conservar herramientas creadas después de la copia.
        """
        Herramienta.objects.create(
            codigo_sku="SQL-ANTES-01",
            nombre_herramienta="Martillo Neumático",
            disponibilidad="8",
        )
        enc_bytes, enc_filename = exportar_backup_sql(cifrar=True, guardar_en_disco=False)
        self.assertTrue(enc_filename.endswith(".sql.enc"))
        self.assertTrue(enc_bytes.startswith(b"SBMENC1:"))
        self.assertNotIn(b"Martillo", enc_bytes)

        # Crear herramienta posterior y modificar la existente
        Herramienta.objects.create(
            codigo_sku="SQL-DESPUES-99",
            nombre_herramienta="Herramienta Posterior SQL",
            disponibilidad="4",
        )
        Herramienta.objects.filter(codigo_sku="SQL-ANTES-01").update(disponibilidad="1")

        session = self.client.session
        session["usuario_documento"] = self.admin.numero_documento
        session["usuario_rol"] = self.admin.rol
        session.save()

        archivo = SimpleUploadedFile(
            enc_filename,
            enc_bytes,
            content_type="application/octet-stream",
        )
        response = self.client.post(
            reverse("configuracion:panel"),
            {"accion": "importar_backup_sql", "archivo_backup": archivo},
            follow=True,
        )
        self.assertEqual(response.status_code, 200)
        self.assertFalse(Herramienta.objects.filter(codigo_sku="SQL-DESPUES-99").exists())
        self.assertEqual(Herramienta.objects.get(codigo_sku="SQL-ANTES-01").disponibilidad, "8")

        # Archivo cifrado alterado debe ser rechazado
        with self.assertRaises(ValueError):
            importar_backup_sql(enc_bytes[:-5] + b"XXXXX")

    def test_backup_sql_plano_compatible_sqlite_postgresql(self):
        """Verifica exportación y restauración de copia SQL plana (.sql) compatible con SQLite y PostgreSQL."""
        Herramienta.objects.create(
            codigo_sku="SQL-PLANO-01",
            nombre_herramienta="Casco Minero",
            disponibilidad="15",
        )
        sql_bytes, sql_filename = exportar_backup_sql(cifrar=False, guardar_en_disco=False)
        self.assertTrue(sql_filename.endswith(".sql"))
        sql_text = sql_bytes.decode("utf-8")
        self.assertIn("BEGIN;", sql_text)
        self.assertIn('DELETE FROM "herramienta";', sql_text)
        self.assertIn('INSERT INTO "herramienta"', sql_text)
        self.assertIn("COMMIT;", sql_text)

        Herramienta.objects.create(
            codigo_sku="SQL-PLANO-POST",
            nombre_herramienta="Posterior",
            disponibilidad="2",
        )
        res = importar_backup_sql(sql_bytes)
        self.assertEqual(res["modo"], "restauracion_completa")
        self.assertFalse(Herramienta.objects.filter(codigo_sku="SQL-PLANO-POST").exists())
        self.assertTrue(Herramienta.objects.filter(codigo_sku="SQL-PLANO-01").exists())
