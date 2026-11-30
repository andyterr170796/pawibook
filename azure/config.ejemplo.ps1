# Copia este archivo como azure/config.local.ps1 y completa los valores. config.local.ps1 NO se sube a GitHub
# (el repo es público): nombres de servidores y usuarios administradores no deben quedar publicados.

# --- Recursos existentes que Pawibook reutiliza (cuenta compartida)
$GrupoExistente      = "rg-de-la-otra-app"          # grupo donde están el servidor PostgreSQL y el registro
$ServidorPostgres    = "nombre-del-servidor-pg"     # sin .postgres.database.azure.com
$AdminPostgres       = "usuario-administrador"      # la clave NO va aquí: se pide al ejecutar la fase "base"
$RegistroImagenes    = "nombreDelRegistroACR"       # sin .azurecr.io

# --- Datos de Pawibook
$CorreoAdmin         = ""                           # correo REAL del administrador de Pawibook (para recuperar la clave)
$CorreoAlertas       = ""                           # a quién avisa Azure si el gasto pasa del presupuesto
$PresupuestoUSD      = 15                           # alerta mensual (Pawibook solo debería gastar ~US$9–11)
