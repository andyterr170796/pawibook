<#
Lanzamiento de Pawibook en Azure (cuenta compartida; base de datos dentro del servidor PostgreSQL existente).

  .\azure\lanzar.ps1                    PLAN: revisa todo y muestra lo que hará. NO cambia nada en Azure.
  .\azure\lanzar.ps1 -Fase base         1) Crea la base "pawibook" y su usuario en el servidor existente. Costo: US$0.
  .\azure\lanzar.ps1 -Fase app          2) Crea grupo, registros, disco de fotos, entorno, imagen y la app.
                                           >>> DESDE AQUÍ AZURE EMPIEZA A COBRAR (~US$9–11 al mes) <<<
  .\azure\lanzar.ps1 -Fase dominios     3) Cuando los registros DNS ya existen en Porkbun: dominios y certificados.
  .\azure\lanzar.ps1 -Fase actualizar   Cada vez que cambie el código: imagen nueva y nueva versión de la app.

Requisitos: az login, azure/config.local.ps1 completo y Python con psycopg (para la fase base).
Claves: se generan UNA vez y se guardan en azure/credenciales.local.json (no se sube a GitHub). Si se
pierden, la app sigue funcionando (son secretos en Azure), pero guárdalas en un gestor de contraseñas.
#>
param(
    [ValidateSet("plan", "base", "app", "dominios", "actualizar")]
    [string]$Fase = "plan"
)
$ErrorActionPreference = "Stop"
$Raiz = Split-Path -Parent $PSScriptRoot
$ConfigLocal = Join-Path $PSScriptRoot "config.local.ps1"
if (-not (Test-Path $ConfigLocal)) {
    throw "Falta azure/config.local.ps1: copia azure/config.ejemplo.ps1 con ese nombre y completa los valores."
}
. $ConfigLocal

# --- Recursos nuevos de Pawibook: en Central US, junto al servidor PostgreSQL (la web no se vuelve lenta)
$Region       = "centralus"
$Grupo        = "rg-pawibook-prod"
$EntornoApp   = "cae-pawibook-prod"
$App          = "pawibook"
$Espacio      = "log-pawibook-prod"
$Disco        = "fotos"             # nombre del almacenamiento en el entorno (Azure Files)
$BaseDatos    = "pawibook"
$UsuarioBD    = "pawibook_app"
$Dominios     = @("pawibook.com", "www.pawibook.com", "business.pawibook.com")
$Credenciales = Join-Path $PSScriptRoot "credenciales.local.json"

# =====================================================================  ayudas

function AzOk {
    # Ejecuta az y se detiene si falla (PowerShell 5.1 no se detiene solo con programas externos).
    # az escribe avisos y progreso en stderr aunque todo salga bien; en PowerShell 5.1, con "Stop", eso
    # cortaría el script. Se deja pasar y lo que decide es el código de salida.
    $ErrorActionPreference = "Continue"
    $salida = & az @args
    if ($LASTEXITCODE -ne 0) { throw "Falló: az $($args[0..2] -join ' ') ..." }
    return $salida
}
function AzQuieto {
    # Para preguntar si algo existe: "no existe" no debe detener el script. En PowerShell 5.1, con
    # $ErrorActionPreference = "Stop", hasta un error de az redirigido a $null corta la ejecución.
    $ErrorActionPreference = "Continue"
    $salida = & az @args 2>$null
    return $salida
}
function Pedir-Clave-Ventana($titulo, $texto) {
    # Ventana de Windows para escribir una clave cuando no hay consola interactiva (p. ej. desde VS Code).
    Add-Type -AssemblyName System.Windows.Forms
    $f = New-Object Windows.Forms.Form -Property @{ Text = $titulo; Width = 440; Height = 180; TopMost = $true
        StartPosition = "CenterScreen"; FormBorderStyle = "FixedDialog"; MaximizeBox = $false; MinimizeBox = $false }
    $l = New-Object Windows.Forms.Label -Property @{ Text = $texto; Left = 12; Top = 12; Width = 400; Height = 36 }
    $t = New-Object Windows.Forms.TextBox -Property @{ Left = 12; Top = 52; Width = 400; UseSystemPasswordChar = $true }
    $ok = New-Object Windows.Forms.Button -Property @{ Text = "Aceptar"; Left = 256; Top = 92; Width = 75; DialogResult = "OK" }
    $no = New-Object Windows.Forms.Button -Property @{ Text = "Cancelar"; Left = 337; Top = 92; Width = 75; DialogResult = "Cancel" }
    $f.Controls.AddRange(@($l, $t, $ok, $no)); $f.AcceptButton = $ok; $f.CancelButton = $no
    $f.Add_Shown({ $f.Activate(); $t.Focus() })
    $resultado = $f.ShowDialog()
    $clave = $t.Text
    $f.Dispose()
    if ($resultado -ne [Windows.Forms.DialogResult]::OK -or -not $clave) { throw "Se canceló: no se escribió la clave." }
    return $clave
}
function Titulo($texto) { Write-Host ""; Write-Host "=== $texto" -ForegroundColor Cyan }
function Aviso($texto) { Write-Host $texto -ForegroundColor Yellow }
function Bien($texto) { Write-Host "  OK  $texto" -ForegroundColor Green }

function Leer-Env($clave) {
    $ruta = Join-Path $Raiz ".env"
    if (-not (Test-Path $ruta)) { return "" }
    foreach ($linea in Get-Content $ruta -Encoding UTF8) {
        if ($linea -match "^\s*$clave\s*=(.*)$") { return $matches[1].Trim().Trim('"').Trim("'") }
    }
    return ""
}

function Clave-Aleatoria([int]$bytes) {
    $b = New-Object byte[] $bytes
    [System.Security.Cryptography.RandomNumberGenerator]::Create().GetBytes($b)
    return ([Convert]::ToBase64String($b)).TrimEnd('=').Replace('+', '-').Replace('/', '_')
}

function Obtener-Credenciales {
    if (Test-Path $Credenciales) { return Get-Content $Credenciales -Raw -Encoding UTF8 | ConvertFrom-Json }
    $c = [pscustomobject]@{
        secret_key  = Clave-Aleatoria 48                 # firma las cookies de sesión
        clave_bd    = Clave-Aleatoria 24                 # usuario pawibook_app de PostgreSQL
        clave_admin = (Clave-Aleatoria 12) + "Aa1"       # administrador de Pawibook (cumple la política)
        creado      = (Get-Date).ToString("s")
    }
    $c | ConvertTo-Json | Set-Content $Credenciales -Encoding UTF8
    Aviso "  Claves nuevas guardadas en azure/credenciales.local.json (no se sube a GitHub). Guárdalas en un lugar seguro."
    return $c
}

function Comprobar-Sesion {
    $cuenta = & AzQuieto account show --query "{id:id, nombre:name}" -o json | ConvertFrom-Json
    if (-not $cuenta) { throw "Inicia sesión en Azure: az login" }
    return $cuenta
}

function Fqdn-Postgres { return (AzOk postgres flexible-server show -g $GrupoExistente -n $ServidorPostgres --query fullyQualifiedDomainName -o tsv) }

function Existe-App { & AzQuieto containerapp show -n $App -g $Grupo --query name -o tsv | Out-Null; return ($LASTEXITCODE -eq 0) }

function Etiqueta-Imagen {
    $sha = (& git -C $Raiz rev-parse --short HEAD 2>$null)
    $fecha = Get-Date -Format "yyyyMMdd-HHmm"
    if ($sha) { return "$fecha-$sha" } else { return $fecha }
}

function Construir-Imagen {
    $etiqueta = Etiqueta-Imagen
    Titulo "Construyendo la imagen en el registro $RegistroImagenes (pawibook:$etiqueta, unos 2-4 minutos)"
    Push-Location $Raiz
    try { AzOk acr build -r $RegistroImagenes -t "pawibook:$etiqueta" -f Dockerfile . --no-logs -o none | Out-Null }
    finally { Pop-Location }
    Bien "imagen pawibook:$etiqueta"
    return "$RegistroImagenes.azurecr.io/pawibook:$etiqueta"
}

function Yaml-Texto($valor) { return "'" + ([string]$valor).Replace("'", "''") + "'" }

function Mostrar-DNS {
    $ip = AzOk containerapp env show -n $EntornoApp -g $Grupo --query properties.staticIp -o tsv
    $fqdn = AzOk containerapp show -n $App -g $Grupo --query properties.configuration.ingress.fqdn -o tsv
    $verif = AzOk containerapp show -n $App -g $Grupo --query properties.customDomainVerificationId -o tsv
    Titulo "Registros DNS para crear en Porkbun (pawibook.com > DNS)"
    $filas = @(
        [pscustomobject]@{ Tipo = "A";     Host = "(vacío = pawibook.com)"; Valor = $ip },
        [pscustomobject]@{ Tipo = "TXT";   Host = "asuid";                 Valor = $verif },
        [pscustomobject]@{ Tipo = "CNAME"; Host = "www";                   Valor = $fqdn },
        [pscustomobject]@{ Tipo = "TXT";   Host = "asuid.www";             Valor = $verif },
        [pscustomobject]@{ Tipo = "CNAME"; Host = "business";              Valor = $fqdn },
        [pscustomobject]@{ Tipo = "TXT";   Host = "asuid.business";        Valor = $verif }
    )
    $filas | Format-Table -AutoSize | Out-String -Width 200 | Write-Host
    Aviso "  - Reemplaza el registro A de estacionamiento de Porkbun por el de arriba y desactiva el 'URL forwarding' si lo hay."
    Aviso "  - NO borres los registros de Resend (resend._domainkey, send, _dmarc): son los de los correos."
    Aviso "  - Luego ejecuta: .\azure\lanzar.ps1 -Fase dominios   (los certificados HTTPS son gratis)"
}

# =====================================================================  fases

function Fase-Plan {
    Titulo "Plan (no se cambia nada en Azure)"
    $cuenta = Comprobar-Sesion
    Bien "sesión de Azure: suscripción '$($cuenta.nombre)'"
    $pg = AzOk postgres flexible-server show -g $GrupoExistente -n $ServidorPostgres --query "{estado:state, sku:sku.name, region:location}" -o json | ConvertFrom-Json
    Bien "servidor PostgreSQL $ServidorPostgres ($($pg.sku), $($pg.region), $($pg.estado))"
    AzOk acr show -n $RegistroImagenes --query name -o tsv | Out-Null
    Bien "registro de imágenes $RegistroImagenes"
    $existe = (AzOk group exists -n $Grupo) -eq "true"
    if ($existe) { Aviso "  el grupo $Grupo YA existe (la fase app reutiliza lo que encuentre)" } else { Bien "el grupo $Grupo todavía no existe (nada de Pawibook cobra aún)" }
    foreach ($v in "RESEND_API_KEY", "OPENAI_API_KEY", "RESEND_FROM", "PAWIBOOK_MODELO") {
        if (Leer-Env $v) { Bien "$v presente en .env" } else { Aviso "  $v vacío en .env (esa función quedará apagada)" }
    }
    if (-not $CorreoAdmin) { Aviso "  falta CorreoAdmin en azure/config.local.ps1 (correo real del administrador de Pawibook)" }
    if (-not $CorreoAlertas) { Aviso "  falta CorreoAlertas en azure/config.local.ps1 (alerta de presupuesto)" }
    Write-Host ""
    Write-Host "  Fase base      -> base '$BaseDatos' + usuario '$UsuarioBD' (máx. 10 conexiones) en $ServidorPostgres. US`$0."
    Write-Host "  Fase app       -> $Grupo en ${Region}: registros (tope 0.2 GB/día), disco de fotos 10 GB, entorno,"
    Write-Host "                    imagen en $RegistroImagenes y app '$App' (0.25 vCPU / 0.5 GB, 1 réplica), alerta de"
    Write-Host "                    presupuesto de US`$$PresupuestoUSD. EMPIEZA EL COBRO (~US`$9-11 al mes)."
    Write-Host "  Fase dominios  -> $($Dominios -join ', ') con certificados gratis."
}

function Fase-Base {
    Titulo "Fase base: base '$BaseDatos' en $ServidorPostgres (US`$0)"
    Comprobar-Sesion | Out-Null
    $cred = Obtener-Credenciales
    $claveAdmin = $env:PAWIBOOK_PG_ADMIN_CLAVE
    if (-not $claveAdmin) {
        try {
            $segura = Read-Host "Clave del administrador '$AdminPostgres' del servidor PostgreSQL" -AsSecureString
            $claveAdmin = [Runtime.InteropServices.Marshal]::PtrToStringAuto([Runtime.InteropServices.Marshal]::SecureStringToBSTR($segura))
        } catch {
            # Sin consola interactiva: se pide en una ventana de Windows (la clave no pasa por ningún otro lado)
            Aviso "  Escribe la clave en la ventana que se abrió en tu pantalla."
            $claveAdmin = Pedir-Clave-Ventana "Pawibook - fase base" "Clave del administrador '$AdminPostgres' del servidor PostgreSQL (la de Zoria):"
        }
    }
    $ip = ([string](Invoke-RestMethod -Uri "https://api.ipify.org" -TimeoutSec 15)).Trim()
    $regla = "pawibook-lanzamiento-temporal"
    Write-Host "  Abriendo el firewall del servidor SOLO para esta PC ($ip) mientras dure la fase..."
    AzOk postgres flexible-server firewall-rule create -g $GrupoExistente --server-name $ServidorPostgres --name $regla --start-ip-address $ip --end-ip-address $ip -o none | Out-Null
    try {
        $env:PG_HOST = Fqdn-Postgres
        $env:PG_ADMIN_USUARIO = $AdminPostgres
        $env:PG_ADMIN_CLAVE = $claveAdmin
        $env:PG_APP_USUARIO = $UsuarioBD
        $env:PG_APP_CLAVE = $cred.clave_bd
        $env:PG_APP_BASE = $BaseDatos
        $env:PG_APP_CONEXIONES = "10"
        $env:PG_SSLMODE = "require"
        # PowerShell 5.1 corta en la primera línea de error de un programa externo: se juntan las dos salidas
        # y se muestran completas, y el resultado se decide por el código de salida.
        $antes = $ErrorActionPreference
        $ErrorActionPreference = "Continue"
        & python -u (Join-Path $PSScriptRoot "preparar_base.py") 2>&1 | ForEach-Object { Write-Host "  $_" }
        $codigo = $LASTEXITCODE
        $ErrorActionPreference = $antes
        if ($codigo -ne 0) { throw "No se pudo preparar la base (ver el mensaje de arriba)." }
    }
    finally {
        foreach ($v in "PG_ADMIN_CLAVE", "PG_APP_CLAVE") { Remove-Item "Env:$v" -ErrorAction SilentlyContinue }
        AzOk postgres flexible-server firewall-rule delete -g $GrupoExistente --server-name $ServidorPostgres --name $regla --yes -o none | Out-Null
        Write-Host "  Firewall cerrado otra vez (regla temporal eliminada)."
    }
    Bien "base lista. Siguiente: .\azure\lanzar.ps1 -Fase app (cuando quieras empezar a pagar)"
}

function Fase-App {
    Titulo "Fase app: EMPIEZA EL COBRO (~US`$9-11 al mes)"
    if (-not $CorreoAdmin) { throw "Completa CorreoAdmin en azure/config.local.ps1 (correo real del administrador)." }
    $cuenta = Comprobar-Sesion
    $cred = Obtener-Credenciales

    Titulo "Grupo y registros (logs)"
    AzOk group create -n $Grupo -l $Region --tags proyecto=pawibook -o none | Out-Null
    AzOk monitor log-analytics workspace create -g $Grupo -n $Espacio -l $Region --retention-time 30 --quota 0.2 -o none | Out-Null
    $idEspacio = AzOk monitor log-analytics workspace show -g $Grupo -n $Espacio --query customerId -o tsv
    $claveEspacio = AzOk monitor log-analytics workspace get-shared-keys -g $Grupo -n $Espacio --query primarySharedKey -o tsv
    Bien "grupo $Grupo y registros $Espacio (tope de 0.2 GB por día: no puede cobrar sorpresas)"

    Titulo "Disco de fotos (Azure Files, 10 GB)"
    $almacen = "stpawibook" + ($cuenta.id -replace '-', '').Substring(0, 8)
    $hay = & AzQuieto storage account show -n $almacen -g $Grupo --query name -o tsv
    if (-not $hay) {
        AzOk storage account create -n $almacen -g $Grupo -l $Region --sku Standard_LRS --kind StorageV2 --min-tls-version TLS1_2 --allow-blob-public-access false -o none | Out-Null
    }
    $claveAlmacen = AzOk storage account keys list -n $almacen -g $Grupo --query "[0].value" -o tsv
    $hayDisco = & AzQuieto storage share-rm show --storage-account $almacen -g $Grupo --name fotos --query name -o tsv
    if (-not $hayDisco) { AzOk storage share-rm create --storage-account $almacen -g $Grupo --name fotos --quota 10 -o none | Out-Null }
    Bien "almacenamiento $almacen / fotos"

    Titulo "Entorno de Container Apps (unos minutos)"
    $hayEntorno = & AzQuieto containerapp env show -n $EntornoApp -g $Grupo --query name -o tsv
    if (-not $hayEntorno) {
        AzOk containerapp env create -n $EntornoApp -g $Grupo -l $Region --logs-workspace-id $idEspacio --logs-workspace-key $claveEspacio -o none | Out-Null
    }
    AzOk containerapp env storage set -n $EntornoApp -g $Grupo --storage-name $Disco --azure-file-account-name $almacen --azure-file-account-key $claveAlmacen --azure-file-share-name fotos --access-mode ReadWrite -o none | Out-Null
    Bien "entorno $EntornoApp con el disco '$Disco'"

    $imagen = Construir-Imagen

    Titulo "App $App"
    if (-not (Existe-App)) {
        # Primero con una imagen pública: así se crea su identidad y se le da permiso de leer el registro.
        AzOk containerapp create -n $App -g $Grupo --environment $EntornoApp --image mcr.microsoft.com/k8se/quickstart:latest --system-assigned --ingress external --target-port 80 --cpu 0.25 --memory 0.5Gi --min-replicas 1 --max-replicas 1 -o none | Out-Null
    }
    $principal = AzOk containerapp show -n $App -g $Grupo --query identity.principalId -o tsv
    $idRegistro = AzOk acr show -n $RegistroImagenes --query id -o tsv
    & AzQuieto role assignment create --assignee-object-id $principal --assignee-principal-type ServicePrincipal --role AcrPull --scope $idRegistro -o none | Out-Null
    $permisos = AzOk role assignment list --assignee $principal --scope $idRegistro --query "[?roleDefinitionName=='AcrPull'] | length(@)" -o tsv
    if ([int]$permisos -lt 1) { throw "No se pudo dar el permiso AcrPull sobre $RegistroImagenes (¿tu usuario es propietario de la suscripción?)." }
    Write-Host "  Esperando 60 s a que Azure propague el permiso..."; Start-Sleep -Seconds 60
    AzOk containerapp registry set -n $App -g $Grupo --server "$RegistroImagenes.azurecr.io" --identity system -o none | Out-Null
    Bien "permiso para descargar la imagen de $RegistroImagenes"

    $url = "postgresql+psycopg://${UsuarioBD}:$($cred.clave_bd)@$(Fqdn-Postgres):5432/${BaseDatos}?sslmode=require"
    $secretos = [ordered]@{
        "database-url" = $url; "secret-key" = $cred.secret_key; "admin-password" = $cred.clave_admin;
        "resend-api-key" = (Leer-Env "RESEND_API_KEY"); "openai-api-key" = (Leer-Env "OPENAI_API_KEY");
        "google-client-secret" = (Leer-Env "GOOGLE_CLIENT_SECRET"); "facebook-app-secret" = (Leer-Env "FACEBOOK_APP_SECRET")
    }
    $variables = [ordered]@{
        "PAWIBOOK_URL_PUBLICA" = "https://pawibook.com"; "PAWIBOOK_URL_NEGOCIOS" = "https://business.pawibook.com";
        "PAWIBOOK_PROXY" = "azure"; "PAWIBOOK_LOGS" = "consola"; "PAWIBOOK_UPLOADS" = "/datos/uploads";
        "PAWIBOOK_DEMO" = "0"; "PAWIBOOK_ADMIN_EMAIL" = $CorreoAdmin; "TZ" = "America/Lima";
        "RESEND_FROM" = (Leer-Env "RESEND_FROM"); "PAWIBOOK_MODELO" = (Leer-Env "PAWIBOOK_MODELO");
        "PAWIBOOK_MODELO_FILTRO" = (Leer-Env "PAWIBOOK_MODELO_FILTRO");
        "GOOGLE_CLIENT_ID" = (Leer-Env "GOOGLE_CLIENT_ID"); "FACEBOOK_APP_ID" = (Leer-Env "FACEBOOK_APP_ID")
    }
    $refs = [ordered]@{
        "PAWIBOOK_DATABASE_URL" = "database-url"; "PAWIBOOK_SECRET_KEY" = "secret-key";
        "PAWIBOOK_ADMIN_PASSWORD" = "admin-password"; "RESEND_API_KEY" = "resend-api-key"; "OPENAI_API_KEY" = "openai-api-key";
        "GOOGLE_CLIENT_SECRET" = "google-client-secret"; "FACEBOOK_APP_SECRET" = "facebook-app-secret"
    }
    foreach ($k in @($secretos.Keys)) {
        if (-not $secretos[$k]) {
            $secretos.Remove($k)
            foreach ($v in @($refs.Keys)) { if ($refs[$v] -eq $k) { $refs.Remove($v); Aviso "  $v vacío en .env: esa función queda apagada" } }
        }
    }
    foreach ($k in @($variables.Keys)) { if (-not $variables[$k]) { $variables.Remove($k) } }
    $y = New-Object System.Text.StringBuilder
    [void]$y.AppendLine("properties:")
    [void]$y.AppendLine("  configuration:")
    [void]$y.AppendLine("    activeRevisionsMode: Single")
    [void]$y.AppendLine("    ingress:")
    [void]$y.AppendLine("      external: true")
    [void]$y.AppendLine("      targetPort: 8000")
    [void]$y.AppendLine("      transport: auto")
    [void]$y.AppendLine("      allowInsecure: false")
    [void]$y.AppendLine("    registries:")
    [void]$y.AppendLine("      - server: $RegistroImagenes.azurecr.io")
    [void]$y.AppendLine("        identity: system")
    [void]$y.AppendLine("    secrets:")
    foreach ($k in $secretos.Keys) { [void]$y.AppendLine("      - name: $k"); [void]$y.AppendLine("        value: $(Yaml-Texto $secretos[$k])") }
    [void]$y.AppendLine("  template:")
    [void]$y.AppendLine("    containers:")
    [void]$y.AppendLine("      - name: pawibook")
    [void]$y.AppendLine("        image: $imagen")
    [void]$y.AppendLine("        resources:")
    [void]$y.AppendLine("          cpu: 0.25")
    [void]$y.AppendLine("          memory: 0.5Gi")
    [void]$y.AppendLine("        env:")
    foreach ($k in $variables.Keys) { [void]$y.AppendLine("          - name: $k"); [void]$y.AppendLine("            value: $(Yaml-Texto $variables[$k])") }
    foreach ($k in $refs.Keys) { [void]$y.AppendLine("          - name: $k"); [void]$y.AppendLine("            secretRef: $($refs[$k])") }
    [void]$y.AppendLine("        probes:")
    [void]$y.AppendLine("          - type: Startup")
    [void]$y.AppendLine("            httpGet: { path: /salud, port: 8000 }")
    [void]$y.AppendLine("            periodSeconds: 5")
    [void]$y.AppendLine("            failureThreshold: 30")
    [void]$y.AppendLine("          - type: Liveness")
    [void]$y.AppendLine("            httpGet: { path: /salud, port: 8000 }")
    [void]$y.AppendLine("            periodSeconds: 30")
    [void]$y.AppendLine("          - type: Readiness")
    [void]$y.AppendLine("            httpGet: { path: /salud, port: 8000 }")
    [void]$y.AppendLine("            periodSeconds: 10")
    [void]$y.AppendLine("        volumeMounts:")
    [void]$y.AppendLine("          - volumeName: fotos")
    [void]$y.AppendLine("            mountPath: /datos")
    [void]$y.AppendLine("    scale:")
    [void]$y.AppendLine("      minReplicas: 1")
    [void]$y.AppendLine("      maxReplicas: 1")
    [void]$y.AppendLine("    volumes:")
    [void]$y.AppendLine("      - name: fotos")
    [void]$y.AppendLine("        storageType: AzureFile")
    [void]$y.AppendLine("        storageName: $Disco")
    [void]$y.AppendLine("        mountOptions: 'uid=1000,gid=1000,dir_mode=0750,file_mode=0640,nobrl'")
    $archivoYaml = Join-Path $env:TEMP ("pawibook-" + [guid]::NewGuid().ToString("N") + ".yaml")
    try {
        [IO.File]::WriteAllText($archivoYaml, $y.ToString(), (New-Object System.Text.UTF8Encoding $false))
        AzOk containerapp update -n $App -g $Grupo --yaml $archivoYaml -o none | Out-Null
    }
    finally { Remove-Item $archivoYaml -ErrorAction SilentlyContinue }   # tenía secretos: no se deja en disco
    Bien "app $App con la imagen nueva, sus secretos y el disco de fotos"

    if ($CorreoAlertas) {
        Titulo "Alerta de presupuesto (US`$$PresupuestoUSD al mes para $Grupo)"
        $inicio = (Get-Date -Day 1).ToString("yyyy-MM-01T00:00:00Z")
        $cuerpo = @{ properties = @{ category = "Cost"; amount = $PresupuestoUSD; timeGrain = "Monthly";
                timePeriod = @{ startDate = $inicio };
                notifications = @{
                    real80 = @{ enabled = $true; operator = "GreaterThan"; threshold = 80; thresholdType = "Actual"; contactEmails = @($CorreoAlertas) };
                    pronostico100 = @{ enabled = $true; operator = "GreaterThan"; threshold = 100; thresholdType = "Forecasted"; contactEmails = @($CorreoAlertas) } } } }
        $archivo = Join-Path $env:TEMP "pawibook-presupuesto.json"
        $cuerpo | ConvertTo-Json -Depth 6 | Set-Content $archivo -Encoding ASCII
        $urlPresupuesto = "https://management.azure.com/subscriptions/$($cuenta.id)/resourceGroups/$Grupo/providers/Microsoft.Consumption/budgets/presupuesto-pawibook?api-version=2023-05-01"
        AzOk rest --method put --url $urlPresupuesto --body "@$archivo" -o none | Out-Null
        Remove-Item $archivo -ErrorAction SilentlyContinue
        Bien "alerta al 80 % del gasto real y al 100 % del pronóstico"
    } else { Aviso "  Sin CorreoAlertas: no se creó la alerta de presupuesto." }

    $fqdn = AzOk containerapp show -n $App -g $Grupo --query properties.configuration.ingress.fqdn -o tsv
    Titulo "Comprobación"
    try { $r = Invoke-RestMethod -Uri "https://$fqdn/salud" -TimeoutSec 60; Bien "https://$fqdn/salud -> $($r | ConvertTo-Json -Compress)" }
    catch { Aviso "  Aún no responde https://$fqdn/salud (puede tardar 1-2 minutos). Revisa: az containerapp logs show -n $App -g $Grupo" }
    Mostrar-DNS
}

function Fase-Dominios {
    Titulo "Fase dominios"
    Comprobar-Sesion | Out-Null
    foreach ($d in $Dominios) {
        $metodo = "CNAME"; if ($d -eq "pawibook.com") { $metodo = "HTTP" }
        & AzQuieto containerapp hostname add -n $App -g $Grupo --hostname $d -o none | Out-Null
        Write-Host "  $d : validando y emitiendo certificado gratis ($metodo)..."
        AzOk containerapp hostname bind -n $App -g $Grupo --hostname $d --environment $EntornoApp --validation-method $metodo -o none | Out-Null
        Bien "https://$d"
    }
}

# Configuración opcional que se copia del .env a la app en cada actualización (vacía = esa función apagada).
# Las que tienen Secreto se guardan como secretos de Azure; el resto como variables normales.
$Opcionales = @(
    @{ Var = "GOOGLE_CLIENT_ID";         Secreto = $null },
    @{ Var = "GOOGLE_CLIENT_SECRET";     Secreto = "google-client-secret" },
    @{ Var = "FACEBOOK_APP_ID";          Secreto = $null },
    @{ Var = "FACEBOOK_APP_SECRET";      Secreto = "facebook-app-secret" },
    @{ Var = "PAWIBOOK_MODELO";          Secreto = $null },
    @{ Var = "PAWIBOOK_MODELO_FILTRO";   Secreto = $null },
    @{ Var = "PAWIBOOK_SUPERADMIN";      Secreto = "superadmin-email" },
    @{ Var = "PAWIBOOK_CLARITY_ID";      Secreto = $null },
    @{ Var = "PAWIBOOK_VAPID_PUBLICA";   Secreto = $null },
    @{ Var = "PAWIBOOK_VAPID_PRIVADA";   Secreto = "vapid-privada" },
    @{ Var = "PAWIBOOK_OCULTAR_PROVEEDORES"; Secreto = $null }
)

function Fase-Actualizar {
    Comprobar-Sesion | Out-Null
    if (-not (Existe-App)) { throw "La app todavía no existe: primero -Fase app." }
    $imagen = Construir-Imagen
    $secretos = @(); $variables = @(); $nombres = @()
    foreach ($o in $Opcionales) {
        $valor = Leer-Env $o.Var
        if (-not $valor) { continue }
        $nombres += $o.Var
        if ($o.Secreto) { $secretos += "$($o.Secreto)=$valor"; $variables += "$($o.Var)=secretref:$($o.Secreto)" }
        else { $variables += "$($o.Var)=$valor" }
    }
    if ($secretos.Count) { AzOk containerapp secret set -n $App -g $Grupo --secrets @secretos -o none | Out-Null }
    # Lo que se borró del .env también se quita de la app (p. ej. volver a mostrar un botón oculto)
    $actuales = @(AzOk containerapp show -n $App -g $Grupo --query "properties.template.containers[0].env[].name" -o tsv)
    $quitar = @($Opcionales | Where-Object { -not (Leer-Env $_.Var) -and ($actuales -contains $_.Var) } | ForEach-Object { $_.Var })
    $orden = @("containerapp", "update", "-n", $App, "-g", $Grupo, "--image", $imagen, "-o", "none")
    if ($variables.Count) { $orden += "--set-env-vars"; $orden += $variables }
    if ($quitar.Count) { $orden += "--remove-env-vars"; $orden += $quitar; Aviso "  se quitan de la app (ya no están en .env): $($quitar -join ', ')" }
    AzOk @orden | Out-Null
    if ($nombres.Count) { Bien "configuración opcional desde .env: $($nombres -join ', ')" }
    Bien "nueva versión publicada ($imagen). Las fotos y la base no se tocan."
}

switch ($Fase) {
    "plan"       { Fase-Plan }
    "base"       { Fase-Base }
    "app"        { Fase-App }
    "dominios"   { Fase-Dominios }
    "actualizar" { Fase-Actualizar }
}
