param(
    [string]$StackName = "andaaz-se",
    [string]$Region = "us-east-1",
    [string]$BedrockModelId = "us.amazon.nova-pro-v1:0",
    [string]$AllowedOrigin = "*",
    [string]$FeaturedRecipeId = ""
)

$ErrorActionPreference = "Stop"

function Require-Command([string]$Name, [string]$Hint) {
    if (-not (Get-Command $Name -ErrorAction SilentlyContinue)) {
        Write-Error "$Name is not installed or not on PATH. $Hint"
        exit 1
    }
}

Require-Command "aws" "Install with: winget install -e --id Amazon.AWSCLI"
Require-Command "sam" "Install with: winget install -e --id Amazon.SAM-CLI"

Write-Host "Checking AWS credentials..." -ForegroundColor Cyan
$identity = aws sts get-caller-identity --output json | ConvertFrom-Json
if ($LASTEXITCODE -ne 0) {
    Write-Error "AWS credentials are not configured. Run: aws configure"
    exit 1
}
Write-Host "Authenticated as: $($identity.Arn)" -ForegroundColor Green

$repoRoot = Resolve-Path (Join-Path $PSScriptRoot "..")
Push-Location $repoRoot
try {
    $dockerReady = $false
    if (Get-Command "docker" -ErrorAction SilentlyContinue) {
        docker info *> $null
        if ($LASTEXITCODE -eq 0) { $dockerReady = $true }
    }

    if ($dockerReady) {
        Write-Host "Building Lambda package with Docker (sam build --use-container)..." -ForegroundColor Cyan
        sam build --use-container --template-file template.yaml
        if ($LASTEXITCODE -ne 0) { throw "sam build failed." }

        Write-Host "Deploying stack '$StackName' to $Region..." -ForegroundColor Cyan
        sam deploy `
            --stack-name $StackName `
            --region $Region `
            --resolve-s3 `
            --capabilities CAPABILITY_IAM `
            --no-confirm-changeset `
            --no-fail-on-empty-changeset `
            --parameter-overrides "BedrockModelId=$BedrockModelId AllowedOrigin=$AllowedOrigin"
        if ($LASTEXITCODE -ne 0) { throw "sam deploy failed." }
    }
    else {
        Write-Host "Docker not running; staging Linux x86_64 Python 3.11 wheels into .build/backend..." -ForegroundColor Yellow
        $buildDir = Join-Path $repoRoot ".build"
        $backendOut = Join-Path $buildDir "backend"
        if (Test-Path $buildDir) { Remove-Item -Recurse -Force $buildDir }
        New-Item -ItemType Directory -Force -Path $backendOut | Out-Null

        Copy-Item -Recurse (Join-Path $repoRoot "backend\src") (Join-Path $backendOut "src")

        if (Get-Command "uv" -ErrorAction SilentlyContinue) {
            Write-Host "Using uv for accurate Linux x86_64 marker resolution..." -ForegroundColor Cyan
            uv pip install `
                --requirement (Join-Path $repoRoot "backend\requirements.txt") `
                --target $backendOut `
                --python-platform x86_64-unknown-linux-gnu `
                --python-version 3.11 `
                --only-binary :all:
        }
        else {
            $pyExe = Join-Path $repoRoot ".venv\Scripts\python.exe"
            if (-not (Test-Path $pyExe)) { $pyExe = "python" }
            & $pyExe -m pip install `
                --requirement (Join-Path $repoRoot "backend\requirements.txt") `
                --target $backendOut `
                --platform manylinux2014_x86_64 `
                --implementation cp `
                --python-version 3.11 `
                --only-binary=:all: `
                --upgrade
        }
        if ($LASTEXITCODE -ne 0) {
            throw "Failed to install Linux wheels without Docker. Install uv or start Docker Desktop."
        }

        Copy-Item (Join-Path $repoRoot "template.yaml") (Join-Path $buildDir "template.yaml")

        Write-Host "Deploying stack '$StackName' to $Region..." -ForegroundColor Cyan
        sam deploy `
            --template-file (Join-Path $buildDir "template.yaml") `
            --stack-name $StackName `
            --region $Region `
            --resolve-s3 `
            --capabilities CAPABILITY_IAM `
            --no-confirm-changeset `
            --no-fail-on-empty-changeset `
            --parameter-overrides "BedrockModelId=$BedrockModelId AllowedOrigin=$AllowedOrigin"
        if ($LASTEXITCODE -ne 0) { throw "sam deploy failed." }
    }

    Write-Host "Reading CloudFormation stack outputs..." -ForegroundColor Cyan
    $outputsJson = aws cloudformation describe-stacks `
        --stack-name $StackName `
        --region $Region `
        --query "Stacks[0].Outputs" `
        --output json
    if ($LASTEXITCODE -ne 0) { throw "Failed to read stack outputs." }

    $outputs = @{}
    foreach ($item in ($outputsJson | ConvertFrom-Json)) {
        $outputs[$item.OutputKey] = $item.OutputValue
    }

    $apiUrl = $outputs["ApiUrl"]
    $frontendBucket = $outputs["FrontendBucketName"]
    $frontendUrl = $outputs["FrontendUrl"]
    $distributionId = $outputs["DistributionId"]

    Write-Host "Writing frontend/config.js (ApiUrl=$apiUrl)" -ForegroundColor Cyan
    $configContent = "window.ANDAAZ_CONFIG = {`n  apiBaseUrl: `"$apiUrl`",`n  featuredRecipeId: `"$FeaturedRecipeId`",`n};`n"
    Set-Content -Path (Join-Path $repoRoot "frontend\config.js") -Value $configContent -Encoding UTF8

    Write-Host "Syncing frontend/ to private S3 bucket s3://$frontendBucket/..." -ForegroundColor Cyan
    aws s3 sync (Join-Path $repoRoot "frontend") "s3://$frontendBucket/" `
        --region $Region `
        --delete `
        --exclude "config.example.js"
    if ($LASTEXITCODE -ne 0) { throw "Frontend S3 sync failed." }

    if ($distributionId) {
        Write-Host "Invalidating CloudFront cache ($distributionId)..." -ForegroundColor Cyan
        aws cloudfront create-invalidation `
            --distribution-id $distributionId `
            --paths "/*" `
            --output json | Out-Null
    }

    Write-Host ""
    Write-Host "Deployment complete!" -ForegroundColor Green
    Write-Host "Live HTTPS URL : $frontendUrl" -ForegroundColor Green
    Write-Host "API Base URL   : $apiUrl" -ForegroundColor Green
    Write-Host "DistributionId : $distributionId" -ForegroundColor Green
    Write-Host "Model ID       : $BedrockModelId" -ForegroundColor Green
    Write-Host ""
    Write-Host "Next: python scripts/smoke_test.py --api-url $apiUrl --audio samples/gajar_halwa.mp3" -ForegroundColor Cyan
    Write-Host "After testing your featured demo recipe, re-run with -FeaturedRecipeId <recipeId> to pin it on the homepage." -ForegroundColor Cyan
}
finally {
    Pop-Location
}
