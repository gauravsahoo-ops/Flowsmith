"""Native AWS connectors for catalog conversion batch 26.

This batch adds a shared SigV4 signer and 13 explicit AWS service connectors.
Each operation names the real AWS action or JSON target; the shared connector
signs the actual request. AWS S3 is already served by the dedicated native
``s3`` connector and is intentionally not duplicated here.
"""

from __future__ import annotations

from app.connectors.aws_rest import AwsOperation, AwsSpec, build_aws_connectors


BATCH26_CATALOG_KEYS = frozenset({
    "aws_certificate_manager",
    "aws_cognito",
    "aws_comprehend",
    "aws_dynamo_d_b",
    "aws_elb",
    "aws_iam",
    "aws_lambda",
    "aws_rekognition",
    "aws_ses",
    "aws_sns",
    "aws_sqs",
    "aws_textract",
    "aws_transcribe",
})


VENDOR_SPECS: dict[str, AwsSpec] = {
    "aws_certificate_manager": AwsSpec(
        key="aws_certificate_manager",
        display_name="AWS Certificate Manager",
        description="AWS ACM certificates and certificate requests.",
        category="developer",
        service="acm",
        base_url="https://acm.{region}.amazonaws.com",
        protocol="json",
        api_version="2015-12-08",
        operations={
            "list_certificates": AwsOperation(
                "list_certificates", "List Certificates", "POST",
                target="CertificateManager.ListCertificates",
                body_defaults={},
            ),
            "describe_certificate": AwsOperation(
                "describe_certificate", "Describe Certificate", "POST",
                target="CertificateManager.DescribeCertificate",
                requires=("certificate_arn",),
                body_defaults={"CertificateArn": "{certificate_arn}"},
            ),
            "request_certificate": AwsOperation(
                "request_certificate", "Request Certificate", "POST",
                target="CertificateManager.RequestCertificate",
                requires=("domain_name",),
                retryable=False,
                idempotency="non_idempotent",
                body_defaults={"DomainName": "{domain_name}"},
            ),
        },
    ),
    "aws_cognito": AwsSpec(
        key="aws_cognito",
        display_name="AWS Cognito",
        description="AWS Cognito user pools and users.",
        category="developer",
        service="cognito-idp",
        base_url="https://cognito-idp.{region}.amazonaws.com",
        protocol="json",
        api_version="2016-04-18",
        operations={
            "list_user_pools": AwsOperation(
                "list_user_pools", "List User Pools", "POST",
                target="AWSCognitoIdentityProviderService.ListUserPools",
                body_defaults={"MaxResults": 60},
            ),
            "list_users": AwsOperation(
                "list_users", "List Users", "POST",
                target="AWSCognitoIdentityProviderService.ListUsers",
                requires=("user_pool_id",),
                body_defaults={"UserPoolId": "{user_pool_id}"},
            ),
            "admin_get_user": AwsOperation(
                "admin_get_user", "Admin Get User", "POST",
                target="AWSCognitoIdentityProviderService.AdminGetUser",
                requires=("user_pool_id", "username"),
                body_defaults={
                    "UserPoolId": "{user_pool_id}",
                    "Username": "{username}",
                },
            ),
        },
    ),
    "aws_comprehend": AwsSpec(
        key="aws_comprehend",
        display_name="AWS Comprehend",
        description="AWS Comprehend text sentiment, entities, and language detection.",
        category="analytics",
        service="comprehend",
        base_url="https://comprehend.{region}.amazonaws.com",
        protocol="json",
        api_version="2017-11-27",
        operations={
            "detect_sentiment": AwsOperation(
                "detect_sentiment", "Detect Sentiment", "POST",
                target="Comprehend_20171127.DetectSentiment",
                requires=("text",),
                body_defaults={"Text": "{text}", "LanguageCode": "en"},
            ),
            "detect_entities": AwsOperation(
                "detect_entities", "Detect Entities", "POST",
                target="Comprehend_20171127.DetectEntities",
                requires=("text",),
                body_defaults={"Text": "{text}", "LanguageCode": "en"},
            ),
            "detect_dominant_language": AwsOperation(
                "detect_dominant_language", "Detect Dominant Language", "POST",
                target="Comprehend_20171127.DetectDominantLanguage",
                requires=("text",),
                body_defaults={"Text": "{text}"},
            ),
        },
    ),
    "aws_dynamo_d_b": AwsSpec(
        key="aws_dynamo_d_b",
        display_name="AWS DynamoDB",
        description="AWS DynamoDB table item reads, writes, and scans.",
        category="database",
        service="dynamodb",
        base_url="https://dynamodb.{region}.amazonaws.com",
        protocol="json",
        api_version="2012-08-10",
        content_type="application/x-amz-json-1.0",
        operations={
            "put_item": AwsOperation(
                "put_item", "Put Item", "POST",
                target="DynamoDB_20120810.PutItem",
                requires=("table_name",),
                retryable=False,
                idempotency="non_idempotent",
                body_defaults={"TableName": "{table_name}"},
            ),
            "get_item": AwsOperation(
                "get_item", "Get Item", "POST",
                target="DynamoDB_20120810.GetItem",
                requires=("table_name",),
                body_defaults={"TableName": "{table_name}"},
            ),
            "update_item": AwsOperation(
                "update_item", "Update Item", "POST",
                target="DynamoDB_20120810.UpdateItem",
                requires=("table_name",),
                retryable=False,
                idempotency="non_idempotent",
                body_defaults={"TableName": "{table_name}"},
            ),
            "delete_item": AwsOperation(
                "delete_item", "Delete Item", "POST",
                target="DynamoDB_20120810.DeleteItem",
                requires=("table_name",),
                retryable=False,
                idempotency="non_idempotent",
                body_defaults={"TableName": "{table_name}"},
            ),
            "scan": AwsOperation(
                "scan", "Scan Table", "POST",
                target="DynamoDB_20120810.Scan",
                requires=("table_name",),
                body_defaults={"TableName": "{table_name}"},
            ),
        },
    ),
    "aws_elb": AwsSpec(
        key="aws_elb",
        display_name="AWS ELB",
        description="AWS Elastic Load Balancing load balancers, listeners, and target groups.",
        category="developer",
        service="elasticloadbalancing",
        base_url="https://elasticloadbalancing.{region}.amazonaws.com",
        protocol="query",
        api_version="2012-06-01",
        operations={
            "describe_load_balancers": AwsOperation(
                "describe_load_balancers", "Describe Load Balancers", "POST",
                action="DescribeLoadBalancers",
            ),
            "describe_target_groups": AwsOperation(
                "describe_target_groups", "Describe Target Groups", "POST",
                action="DescribeTargetGroups",
            ),
            "describe_listeners": AwsOperation(
                "describe_listeners", "Describe Listeners", "POST",
                action="DescribeListeners",
                requires=("load_balancer_arn",),
                query_defaults={"LoadBalancerArn": "{load_balancer_arn}"},
            ),
        },
    ),
    "aws_iam": AwsSpec(
        key="aws_iam",
        display_name="AWS IAM",
        description="AWS IAM users and roles.",
        category="developer",
        service="iam",
        base_url="https://iam.amazonaws.com",
        protocol="query",
        api_version="2010-05-08",
        default_region="us-east-1",
        signing_region="us-east-1",
        operations={
            "list_users": AwsOperation(
                "list_users", "List Users", "POST", action="ListUsers",
            ),
            "get_user": AwsOperation(
                "get_user", "Get User", "POST", action="GetUser",
                requires=("user_name",),
                query_defaults={"UserName": "{user_name}"},
            ),
            "create_user": AwsOperation(
                "create_user", "Create User", "POST", action="CreateUser",
                requires=("user_name",),
                retryable=False,
                idempotency="non_idempotent",
                query_defaults={"UserName": "{user_name}"},
            ),
            "delete_user": AwsOperation(
                "delete_user", "Delete User", "POST", action="DeleteUser",
                requires=("user_name",),
                retryable=False,
                idempotency="non_idempotent",
                query_defaults={"UserName": "{user_name}"},
            ),
            "list_roles": AwsOperation(
                "list_roles", "List Roles", "POST", action="ListRoles",
            ),
        },
    ),
    "aws_lambda": AwsSpec(
        key="aws_lambda",
        display_name="AWS Lambda",
        description="AWS Lambda functions and synchronous or asynchronous invocation.",
        category="developer",
        service="lambda",
        base_url="https://lambda.{region}.amazonaws.com",
        protocol="json",
        api_version="2015-03-31",
        content_type="application/json",
        operations={
            "invoke": AwsOperation(
                "invoke", "Invoke Function", "POST",
                path="/2015-03-31/functions/{function_name}/invocations",
                requires=("function_name",),
                retryable=False,
                idempotency="non_idempotent",
                static_headers=(("X-Amz-Invocation-Type", "RequestResponse"),),
            ),
            "invoke_async": AwsOperation(
                "invoke_async", "Invoke Function Async", "POST",
                path="/2015-03-31/functions/{function_name}/invocations",
                requires=("function_name",),
                retryable=False,
                idempotency="non_idempotent",
                static_headers=(("X-Amz-Invocation-Type", "Event"),),
            ),
            "list_functions": AwsOperation(
                "list_functions", "List Functions", "GET",
                path="/2015-03-31/functions/",
            ),
            "get_function": AwsOperation(
                "get_function", "Get Function", "GET",
                path="/2015-03-31/functions/{function_name}",
                requires=("function_name",),
            ),
        },
    ),
    "aws_rekognition": AwsSpec(
        key="aws_rekognition",
        display_name="AWS Rekognition",
        description="AWS Rekognition image labels, faces, and celebrities.",
        category="analytics",
        service="rekognition",
        base_url="https://rekognition.{region}.amazonaws.com",
        protocol="json",
        api_version="2016-06-27",
        operations={
            "detect_labels": AwsOperation(
                "detect_labels", "Detect Labels", "POST",
                target="RekognitionService.DetectLabels",
                requires=("image_base64",),
                body_defaults={"Image": {"Bytes": "{image_base64}"}},
            ),
            "detect_faces": AwsOperation(
                "detect_faces", "Detect Faces", "POST",
                target="RekognitionService.DetectFaces",
                requires=("image_base64",),
                body_defaults={"Image": {"Bytes": "{image_base64}"}},
            ),
            "recognize_celebrities": AwsOperation(
                "recognize_celebrities", "Recognize Celebrities", "POST",
                target="RekognitionService.RecognizeCelebrities",
                requires=("image_base64",),
                body_defaults={"Image": {"Bytes": "{image_base64}"}},
            ),
        },
    ),
    "aws_ses": AwsSpec(
        key="aws_ses",
        display_name="AWS SES",
        description="AWS Simple Email Service sending and account status.",
        category="communication",
        service="ses",
        base_url="https://email.{region}.amazonaws.com",
        protocol="query",
        api_version="2010-12-01",
        operations={
            "send_email": AwsOperation(
                "send_email", "Send Email", "POST", action="SendEmail",
                requires=("source", "to_address", "subject", "text_body"),
                retryable=False,
                idempotency="non_idempotent",
                query_defaults={
                    "Source": "{source}",
                    "Destination.ToAddresses.member.1": "{to_address}",
                    "Message.Subject.Data": "{subject}",
                    "Message.Body.Text.Data": "{text_body}",
                },
            ),
            "list_verified_email_addresses": AwsOperation(
                "list_verified_email_addresses", "List Verified Email Addresses", "POST",
                action="ListVerifiedEmailAddresses",
            ),
            "get_send_quota": AwsOperation(
                "get_send_quota", "Get Send Quota", "POST", action="GetSendQuota",
            ),
        },
    ),
    "aws_sns": AwsSpec(
        key="aws_sns",
        display_name="AWS SNS",
        description="AWS Simple Notification Service topics, subscriptions, and publishing.",
        category="communication",
        service="sns",
        base_url="https://sns.{region}.amazonaws.com",
        protocol="query",
        api_version="2010-03-31",
        operations={
            "publish": AwsOperation(
                "publish", "Publish Message", "POST", action="Publish",
                requires=("topic_arn", "message"),
                retryable=False,
                idempotency="non_idempotent",
                query_defaults={"TopicArn": "{topic_arn}", "Message": "{message}"},
            ),
            "create_topic": AwsOperation(
                "create_topic", "Create Topic", "POST", action="CreateTopic",
                requires=("name",),
                retryable=False,
                idempotency="non_idempotent",
                query_defaults={"Name": "{name}"},
            ),
            "list_topics": AwsOperation(
                "list_topics", "List Topics", "POST", action="ListTopics",
            ),
            "delete_topic": AwsOperation(
                "delete_topic", "Delete Topic", "POST", action="DeleteTopic",
                requires=("topic_arn",),
                retryable=False,
                idempotency="non_idempotent",
                query_defaults={"TopicArn": "{topic_arn}"},
            ),
            "subscribe": AwsOperation(
                "subscribe", "Subscribe", "POST", action="Subscribe",
                requires=("topic_arn", "protocol", "endpoint"),
                retryable=False,
                idempotency="non_idempotent",
                query_defaults={
                    "TopicArn": "{topic_arn}",
                    "Protocol": "{protocol}",
                    "Endpoint": "{endpoint}",
                },
            ),
        },
    ),
    "aws_sqs": AwsSpec(
        key="aws_sqs",
        display_name="AWS SQS",
        description="AWS Simple Queue Service queues and messages.",
        category="developer",
        service="sqs",
        base_url="https://sqs.{region}.amazonaws.com",
        protocol="query",
        api_version="2012-11-05",
        operations={
            "send_message": AwsOperation(
                "send_message", "Send Message", "POST", action="SendMessage",
                requires=("queue_url", "message_body"),
                retryable=False,
                idempotency="non_idempotent",
                query_defaults={
                    "QueueUrl": "{queue_url}",
                    "MessageBody": "{message_body}",
                },
            ),
            "receive_message": AwsOperation(
                "receive_message", "Receive Messages", "POST", action="ReceiveMessage",
                requires=("queue_url",),
                query_defaults={"QueueUrl": "{queue_url}"},
            ),
            "delete_message": AwsOperation(
                "delete_message", "Delete Message", "POST", action="DeleteMessage",
                requires=("queue_url", "receipt_handle"),
                retryable=False,
                idempotency="non_idempotent",
                query_defaults={
                    "QueueUrl": "{queue_url}",
                    "ReceiptHandle": "{receipt_handle}",
                },
            ),
            "list_queues": AwsOperation(
                "list_queues", "List Queues", "POST", action="ListQueues",
            ),
            "create_queue": AwsOperation(
                "create_queue", "Create Queue", "POST", action="CreateQueue",
                requires=("queue_name",),
                retryable=False,
                idempotency="non_idempotent",
                query_defaults={"QueueName": "{queue_name}"},
            ),
        },
    ),
    "aws_textract": AwsSpec(
        key="aws_textract",
        display_name="AWS Textract",
        description="AWS Textract document text, tables, forms, and expense analysis.",
        category="analytics",
        service="textract",
        base_url="https://textract.{region}.amazonaws.com",
        protocol="json",
        api_version="2018-06-27",
        operations={
            "detect_document_text": AwsOperation(
                "detect_document_text", "Detect Document Text", "POST",
                target="Textract.DetectDocumentText",
                requires=("document_base64",),
                body_defaults={"Document": {"Bytes": "{document_base64}"}},
            ),
            "analyze_document": AwsOperation(
                "analyze_document", "Analyze Document", "POST",
                target="Textract.AnalyzeDocument",
                requires=("document_base64",),
                body_defaults={
                    "Document": {"Bytes": "{document_base64}"},
                    "FeatureTypes": ["TABLES", "FORMS"],
                },
            ),
            "analyze_expense": AwsOperation(
                "analyze_expense", "Analyze Expense", "POST",
                target="Textract.AnalyzeExpense",
                requires=("document_base64",),
                body_defaults={"Document": {"Bytes": "{document_base64}"}},
            ),
        },
    ),
    "aws_transcribe": AwsSpec(
        key="aws_transcribe",
        display_name="AWS Transcribe",
        description="AWS Transcribe transcription jobs.",
        category="developer",
        service="transcribe",
        base_url="https://transcribe.{region}.amazonaws.com",
        protocol="json",
        api_version="2017-10-26",
        operations={
            "start_transcription_job": AwsOperation(
                "start_transcription_job", "Start Transcription Job", "POST",
                target="Transcribe.StartTranscriptionJob",
                requires=("job_name", "media_uri"),
                retryable=False,
                idempotency="non_idempotent",
                body_defaults={
                    "TranscriptionJobName": "{job_name}",
                    "Media": {"MediaFileUri": "{media_uri}"},
                    "LanguageCode": "en-US",
                },
            ),
            "get_transcription_job": AwsOperation(
                "get_transcription_job", "Get Transcription Job", "POST",
                target="Transcribe.GetTranscriptionJob",
                requires=("job_name",),
                body_defaults={"TranscriptionJobName": "{job_name}"},
            ),
            "list_transcription_jobs": AwsOperation(
                "list_transcription_jobs", "List Transcription Jobs", "POST",
                target="Transcribe.ListTranscriptionJobs",
            ),
            "delete_transcription_job": AwsOperation(
                "delete_transcription_job", "Delete Transcription Job", "POST",
                target="Transcribe.DeleteTranscriptionJob",
                requires=("job_name",),
                retryable=False,
                idempotency="non_idempotent",
                body_defaults={"TranscriptionJobName": "{job_name}"},
            ),
        },
    ),
}


UNSUPPORTED_BATCH26_KEYS: dict[str, str] = {
    "aws_s3": (
        "AWS S3 is already served by the dedicated native 's3' connector, "
        "which exposes the 'aws_s3' node type and a tested SigV4 object API. "
        "Registering a second catalog-conversion connector would duplicate it."
    ),
    "bitwarden": "Requires Bitwarden OAuth2/client-credentials token exchange.",
    "facebook_graph_api": "Requires Meta OAuth2 authorization-code flow.",
    "google_ads": "Requires Google OAuth2 authorization-code flow and refresh.",
    "help_scout": "Requires Help Scout OAuth2 token exchange.",
    "high_level": "Requires HighLevel OAuth2 authorization-code flow.",
    "keap": "Requires Keap OAuth2 authorization-code flow.",
    "linked_in": "Requires LinkedIn OAuth2 authorization-code flow.",
    "microsoft_to_do": "Requires Microsoft Graph OAuth2 authorization-code flow.",
    "pay_pal": "Requires PayPal OAuth2 client-credentials token exchange.",
    "reddit": "Requires Reddit OAuth2 authorization-code flow.",
    "spotify": "Requires Spotify OAuth2 authorization-code flow.",
    "strava": "Requires Strava OAuth2 authorization-code flow.",
    "you_tube": "Requires Google OAuth2 plus resumable binary uploads.",
}


def build_batch26_connectors():
    return build_aws_connectors(VENDOR_SPECS)
