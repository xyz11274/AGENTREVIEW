"""Frozen dense embedding construction for role-local memory."""
from .config import ResearchConfig

def embedding_client(config: ResearchConfig, *, remote_service=None, remote_single_lane_service=None):
    if config.embedding_provider != "qwen3_embedding":
        raise ValueError(f"Unsupported formal embedding provider: {config.embedding_provider}")
    if remote_single_lane_service is not None:
        if remote_service is not None:
            raise ValueError("Choose one explicit remote embedding provider")
        from .embedding_single_lane import RemoteSingleLaneEmbedding
        service = remote_single_lane_service
        identity = service["human_compute_identity"]
        if (identity["model_id"] != config.embedding_model
                or identity["model_revision"] != config.embedding_revision):
            raise ValueError("Remote single-lane encoder differs from the frozen model")
        return RemoteSingleLaneEmbedding(service=service)
    if remote_service is not None:
        from .embedding_remote import RemoteFP32Embedding
        return RemoteFP32Embedding(model=config.embedding_model, revision=config.embedding_revision,
                                   cache_path=config.embedding_cache_path, service=remote_service)
    from memory_evolution.embedding_adapter import create_qwen3_embedding

    return create_qwen3_embedding(
        model_name=config.embedding_model,
        revision=config.embedding_revision,
        cache_path=config.embedding_cache_path,
        device=config.embedding_device,
        cache_namespace="research_v2_runtime_v1",
    )

