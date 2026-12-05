'use client'

import { useCallback, useEffect, useState } from 'react'
import { Box, Loader2, RotateCw, Sparkles } from 'lucide-react'
import { Button } from '@/components/ui/button'
import { ModelViewer } from '@/components/viewer/model-viewer'
import {
  API_BASE_URL,
  createGenerationJob,
  getModelGlbUrl,
  resolveModelUrl,
  type GenerationStatus,
} from '@/lib/api'
import type { LoadedModel } from '@/lib/model-utils'
import { useBackendHealth, useRemoteFileSize } from '@/hooks/use-backend'
import { UploadDropzone } from './upload-dropzone'
import { ImagePreview } from './image-preview'
import { BackendStatus } from './backend-status'
import { GenerationProgress } from './generation-progress'
import { ModelInfoPanel, type ModelSource } from './model-info-panel'
import { DownloadPanel } from './download-panel'

interface ActiveJob {
  id: string
  startedAt: number
}

interface GeneratedModel {
  jobId: string
  url: string
  source: ModelSource
}

export function Studio() {
  const backend = useBackendHealth()
  const [file, setFile] = useState<File | null>(null)
  const [previewUrl, setPreviewUrl] = useState<string | null>(null)
  const [isSubmitting, setIsSubmitting] = useState(false)
  const [submitError, setSubmitError] = useState<string | null>(null)
  const [viewerError, setViewerError] = useState<string | null>(null)
  const [activeJob, setActiveJob] = useState<ActiveJob | null>(null)
  const [generated, setGenerated] = useState<GeneratedModel | null>(null)
  const [loadedModel, setLoadedModel] = useState<LoadedModel | null>(null)

  const modelUrl = generated?.url ?? null
  const source: ModelSource = generated?.source ?? { kind: 'empty' }
  const fileSize = useRemoteFileSize(modelUrl)

  useEffect(() => {
    if (!file) {
      setPreviewUrl(null)
      return
    }
    const url = URL.createObjectURL(file)
    setPreviewUrl(url)
    return () => URL.revokeObjectURL(url)
  }, [file])

  useEffect(() => {
    setLoadedModel(null)
    setViewerError(null)
  }, [modelUrl])

  const handleLoaded = useCallback((model: LoadedModel) => setLoadedModel(model), [])
  const handleViewerError = useCallback(
    (error: Error) => setViewerError(error.message || 'Could not load the generated 3D model.'),
    [],
  )

  function selectFile(next: File | null) {
    setFile(next)
    setSubmitError(null)
  }

  const handleGenerate = useCallback(async () => {
    if (!file) return
    setIsSubmitting(true)
    setSubmitError(null)
    setViewerError(null)
    try {
      const response = await createGenerationJob(file)
      const jobId = response.id || response.job_id
      setActiveJob({ id: jobId, startedAt: Date.now() })
    } catch (error) {
      setSubmitError(error instanceof Error ? error.message : 'Could not start the generation job.')
    } finally {
      setIsSubmitting(false)
    }
  }, [file])

  const handleCompleted = useCallback(
    (job: GenerationStatus) => {
      const resolvedUrl = job.glb_url ? resolveModelUrl(job.glb_url) : getModelGlbUrl(job.id)
      setGenerated({
        jobId: job.id,
        url: resolvedUrl,
        source: {
          kind: 'generated',
          jobId: job.id,
          provider: job.provider,
          durationMs: activeJob ? Date.now() - activeJob.startedAt : undefined,
        },
      })
      setActiveJob(null)
    },
    [activeJob],
  )

  const handleRetry = useCallback(() => {
    setActiveJob(null)
    void handleGenerate()
  }, [handleGenerate])

  const canGenerate = Boolean(file) && !isSubmitting && backend.status === 'online'

  return (
    <div className="grid grid-cols-1 gap-6 lg:grid-cols-[minmax(0,420px)_minmax(0,1fr)]">
      <div className="flex flex-col gap-4">
        {activeJob && previewUrl ? (
          <GenerationProgress
            jobId={activeJob.id}
            startedAt={activeJob.startedAt}
            previewUrl={previewUrl}
            onCompleted={handleCompleted}
            onRetry={handleRetry}
            onCancel={() => setActiveJob(null)}
          />
        ) : (
          <>
            <div className="flex flex-col gap-1">
              <h1 className="text-2xl font-semibold tracking-tight text-balance text-foreground">
                {file ? 'Review your image' : 'Upload an object photo'}
              </h1>
              <p className="text-sm leading-relaxed text-muted-foreground text-pretty">
                {file
                  ? 'Check the preview, then send it to the generation backend.'
                  : 'Upload a PNG or JPG image to generate a real GLB and STL 3D model.'}
              </p>
            </div>

            {file && previewUrl ? (
              <ImagePreview
                file={file}
                previewUrl={previewUrl}
                disabled={isSubmitting}
                onReplace={selectFile}
                onRemove={() => selectFile(null)}
              />
            ) : (
              <UploadDropzone onFileSelected={selectFile} />
            )}

            <Button
              size="lg"
              className="h-12 bg-gradient-to-r from-primary to-accent text-base text-accent-foreground hover:opacity-90"
              disabled={!canGenerate}
              onClick={handleGenerate}
            >
              {isSubmitting ? (
                <Loader2 className="animate-spin" aria-hidden="true" />
              ) : (
                <Sparkles aria-hidden="true" />
              )}
              {isSubmitting ? 'Uploading…' : generated ? 'Generate again' : 'Generate 3D Model'}
            </Button>

            {submitError && (
              <div role="alert" className="flex flex-col gap-2 rounded-xl border border-destructive/30 bg-destructive/10 p-3">
                <p className="text-sm text-destructive">{submitError}</p>
                {file && (
                  <Button variant="outline" size="sm" className="self-start" onClick={handleGenerate} disabled={isSubmitting}>
                    <RotateCw data-icon="inline-start" aria-hidden="true" />
                    Retry
                  </Button>
                )}
              </div>
            )}

            <BackendStatus
              status={backend.status}
              health={backend.health}
              isValidating={backend.isValidating}
              onRecheck={backend.recheck}
            />

            {backend.status === 'offline' && (
              <div role="alert" className="flex flex-col gap-2 rounded-xl border border-destructive/30 bg-destructive/10 p-3">
                <p className="text-sm leading-relaxed text-destructive">
                  Backend is offline. Start FastAPI at{' '}
                  <code className="font-mono text-foreground">{API_BASE_URL}</code> (checked via{' '}
                  <code className="font-mono text-foreground">/health</code>).
                </p>
                <Button variant="outline" size="sm" className="self-start" onClick={() => backend.recheck()}>
                  <RotateCw data-icon="inline-start" aria-hidden="true" />
                  Retry connection
                </Button>
              </div>
            )}
          </>
        )}
      </div>

      <div className="flex flex-col gap-4">
        {generated ? (
          <ModelViewer
            url={generated.url}
            label={`Generated model · ${generated.jobId.slice(0, 8)}`}
            tone="generated"
            className="aspect-square sm:aspect-[4/3] lg:aspect-auto lg:min-h-[520px]"
            onLoaded={handleLoaded}
            onError={handleViewerError}
          />
        ) : (
          <div className="relative flex aspect-square flex-col items-center justify-center gap-3 overflow-hidden rounded-2xl border border-border bg-card p-8 text-center sm:aspect-[4/3] lg:aspect-auto lg:min-h-[520px]">
            <div className="bg-grid pointer-events-none absolute inset-0 opacity-30 [mask-image:radial-gradient(ellipse_at_center,black,transparent_75%)]" />
            <span className="relative flex size-14 items-center justify-center rounded-2xl border border-border bg-background text-muted-foreground">
              <Box className="size-6" aria-hidden="true" />
            </span>
            <div className="relative flex max-w-sm flex-col gap-1">
              <h2 className="text-base font-medium text-foreground">3D viewer ready</h2>
              <p className="text-sm leading-relaxed text-muted-foreground">
                Upload a PNG or JPG image and click <span className="text-foreground">Generate 3D Model</span> to inspect
                your generated mesh here.
              </p>
            </div>
          </div>
        )}

        {viewerError && (
          <p role="alert" className="text-sm text-destructive">
            {viewerError}
          </p>
        )}

        <div className="grid grid-cols-1 gap-4 lg:grid-cols-[minmax(0,1.5fr)_minmax(0,1fr)]">
          <ModelInfoPanel stats={loadedModel?.stats ?? null} fileSize={fileSize} source={source} />
          <DownloadPanel
            jobId={generated?.jobId ?? null}
            baseName={generated ? `transform2shape-${generated.jobId}` : 'transform2shape-model'}
          />
        </div>
      </div>
    </div>
  )
}
