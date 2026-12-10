# Copyright (c) 2023 AccelByte Inc. All Rights Reserved.
# This is licensed software from AccelByte Inc, for limitations
# and restrictions contact your company contract manager.

import json

from datetime import datetime, timezone
from logging import Logger
from typing import Any

from grpc import StatusCode

from accelbyte_py_sdk import AccelByteSDK
from accelbyte_py_sdk.api import cloudsave as cs_service

import observability as obs
from observability import attributes as attr

from service_pb2 import (
    JoinRequest,
    JoinResponse,
    CheckRequest,
    CheckResponse,
    DESCRIPTOR,
)

from service_pb2_grpc import ServiceServicer

from async_messaging.publisher_service_pb2 import PublishMessageRequest
from async_messaging.publisher_service_pb2_grpc import AsyncMessagingPublisherServiceStub


class AsyncService(ServiceServicer):
    full_name: str = DESCRIPTOR.services_by_name["Service"].full_name

    def __init__(
        self,
        sdk: AccelByteSDK,
        logger: Logger,
        publisher_client: AsyncMessagingPublisherServiceStub,
        publish_enabled: bool,
    ) -> None:
        self.sdk = sdk
        self.logger = logger
        self.publisher_client = publisher_client
        self.publish_enabled = publish_enabled

    @staticmethod
    def tag_server_span(namespace: str, player_id: str) -> None:
        """Add the request's identity to the gRPC SERVER span the instrumentation started.

        The instrumentation cannot know the namespace or the player, and every SERVER span must
        carry ags.namespace, plus ags.user.id when acting for a user.
        """
        span = obs.current_span()
        if namespace:
            span.set_attribute(attr.AGS_NAMESPACE, namespace)
        if player_id:
            span.set_attribute(attr.AGS_USER_ID, player_id)

    async def Join(self, request: JoinRequest, context: Any) -> JoinResponse:
        self.tag_server_span(request.namespace, request.player_id)
        topic = "PlayerJoined"
        event = {
            "eventType": "PlayerJoined",
            "playerId": request.player_id,
            "timestamp": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        }
        # The metadata carries this request's trace context, so a consumer can link its handling
        # of the message back to this request.
        metadata = obs.inject_carrier()
        metadata["PlayerId"] = request.player_id

        msg = PublishMessageRequest(
            body=json.dumps(event),
            topic=topic,
            metadata=metadata,
        )
        if not self.publish_enabled:
            # The body is not logged: it is message content, which may hold player data.
            self.logger.info(
                "publishing disabled, message not published",
                extra={
                    attr.MESSAGING_DESTINATION_NAME: topic,
                    attr.AGS_USER_ID: request.player_id,
                },
            )
        else:
            try:
                await self.publisher_client.PublishMessage(msg)
            except Exception as exc:  # pylint: disable=broad-exception-caught
                obs.record_error(
                    self.logger,
                    exc,
                    "failed to publish message",
                    **{attr.MESSAGING_DESTINATION_NAME: topic},
                )
                # The abort detail is a constant: the error text is on the span and the log line,
                # and would make the SERVER span's status description high-cardinality.
                await context.abort(StatusCode.INTERNAL, "failed to publish message")
                return  # Never reached, but needed for type checking
        return JoinResponse()

    async def Check(self, request: CheckRequest, context: Any) -> CheckResponse:
        self.tag_server_span(request.namespace, request.player_id)
        key = f"player_joined_event_{request.player_id}"
        _, error = await cs_service.admin_get_game_record_handler_v1_async(
            key=key,
            namespace=request.namespace,
            sdk=self.sdk,
        )
        if error:
            return CheckResponse(status="data not found")
        return CheckResponse(status="joined")
