<?php
/**
 * Plugin Name: Flowsmith Forminator Bridge
 * Description: Exposes Forminator forms and submissions through authenticated WordPress REST endpoints for the Flowsmith WordPress connector.
 * Version: 1.1.0
 * Author: Flowsmith
 *
 * Install this file in wp-content/mu-plugins/ (recommended) or
 * wp-content/plugins/ and activate it. Requests must use a WordPress
 * Application Password for a user with the manage_options capability.
 *
 * Endpoints:
 *   GET /wp-json/flowsmith/v1/forms
 *   GET /wp-json/flowsmith/v1/forms/{form_id}/submissions
 *
 * Optional submission query parameters:
 *   page, per_page, status (default active; use "all" to include every status),
 *   after (YYYY-MM-DD), before (YYYY-MM-DD), submitted_after (date/time —
 *   returns submissions created at or after that moment, e.g.
 *   "2026-12-19 09:30:00", "2026-12-19T09:30", or ISO 8601 with timezone).
 */

if ( ! defined( 'ABSPATH' ) ) {
	exit;
}

/**
 * Check whether the current application-password user can read Forminator data.
 *
 * @return bool
 */
function flowsmith_forminator_requested_plugin( WP_REST_Request $request ) {
	$plugin = (string) $request->get_param( 'form_plugin' );
	if ( '' === trim( $plugin ) ) {
		$plugin = (string) $request->get_param( 'plugin' );
	}
	$plugin = sanitize_key( '' !== trim( $plugin ) ? $plugin : 'forminator' );
	if ( 'forminator' !== $plugin ) {
		return new WP_Error(
			'flowsmith_form_plugin_unsupported',
			sprintf(
				'Form plugin "%s" is not supported by this bridge yet. Currently supported: forminator.',
				$plugin
			),
			array( 'status' => 400 )
		);
	}
	return $plugin;
}

/**
 * Check whether the current application-password user can read Forminator data.
 *
 * @return bool
 */
function flowsmith_forminator_can_read() {
	return current_user_can( 'manage_options' ) || current_user_can( 'manage_forminator_submissions' );
}

/**
 * List Forminator forms and their fields.
 *
 * @param WP_REST_Request $request Request object.
 * @return WP_REST_Response|WP_Error
 */
function flowsmith_forminator_list_forms( WP_REST_Request $request ) {
	$plugin = flowsmith_forminator_requested_plugin( $request );
	if ( is_wp_error( $plugin ) ) {
		return $plugin;
	}
	if ( ! class_exists( 'Forminator_API' ) ) {
		return new WP_Error(
			'flowsmith_forminator_unavailable',
			'Forminator is not active on this WordPress site.',
			array( 'status' => 503 )
		);
	}

	$forms = array();
	$page  = 1;

	do {
		$batch = Forminator_API::get_forms( null, $page, 100, '' );
		if ( is_wp_error( $batch ) ) {
			return $batch;
		}
		if ( ! is_array( $batch ) || empty( $batch ) ) {
			break;
		}

		foreach ( $batch as $model ) {
			if ( ! is_object( $model ) ) {
				continue;
			}
			$form_id = isset( $model->id ) ? absint( $model->id ) : 0;
			if ( ! $form_id ) {
				continue;
			}

			$title  = isset( $model->name ) && $model->name !== ''
				? $model->name
				: get_the_title( $form_id );
			$status = isset( $model->status ) && $model->status !== ''
				? $model->status
				: (string) get_post_status( $form_id );

			$fields     = array();
			$raw_fields = array();
			if ( method_exists( $model, 'get_real_fields' ) ) {
				$raw_fields = $model->get_real_fields();
			} elseif ( method_exists( $model, 'get_fields' ) ) {
				$raw_fields = $model->get_fields();
			}

			foreach ( (array) $raw_fields as $field ) {
				if ( ! is_object( $field ) ) {
					continue;
				}
				$data = method_exists( $field, 'to_array' ) ? $field->to_array() : array();
				if ( ! is_array( $data ) ) {
					$data = array();
				}
				$element_id = isset( $data['element_id'] )
					? (string) $data['element_id']
					: ( isset( $field->slug ) ? (string) $field->slug : '' );
				if ( '' === $element_id ) {
					continue;
				}
				$label = $element_id;
				if ( isset( $data['field_label'] ) && '' !== (string) $data['field_label'] ) {
					$label = (string) $data['field_label'];
				} elseif ( isset( $data['label'] ) && '' !== (string) $data['label'] ) {
					$label = (string) $data['label'];
				}
				$fields[] = array(
					'id'       => $element_id,
					'label'    => $label,
					'type'     => isset( $data['type'] ) ? (string) $data['type'] : '',
					'required' => ! empty( $data['required'] ),
				);
			}

			$forms[] = array(
				'id'     => $form_id,
				'title'  => (string) $title,
				'status' => (string) $status,
				'fields' => $fields,
			);
		}

		++$page;
	} while ( count( $batch ) === 100 && $page <= 100 );

	return rest_ensure_response(
		array(
			'form_plugin' => $plugin,
			'count'       => count( $forms ),
			'forms'       => $forms,
		)
	);
}

/**
 * Normalize a date/time filter into WordPress site-local MySQL datetime.
 *
 * Naive values are interpreted in the WordPress site timezone. Values with an
 * explicit timezone offset (or trailing Z) are converted to the site timezone.
 *
 * @param string $raw        Raw date/time value.
 * @param string $param_name Parameter name for error messages.
 * @return string|WP_Error
 */
function flowsmith_forminator_normalize_datetime( $raw, $param_name ) {
	$value = trim( (string) $raw );
	if ( '' === $value ) {
		return '';
	}
	$tz = function_exists( 'wp_timezone' ) ? wp_timezone() : new DateTimeZone( 'UTC' );
	try {
		if ( preg_match( '/(Z|[+-]\d{2}:?\d{2})$/i', $value ) ) {
			$dt = new DateTimeImmutable( $value );
			$dt = $dt->setTimezone( $tz );
		} else {
			$dt = new DateTimeImmutable( $value, $tz );
		}
	} catch ( Exception $e ) {
		return new WP_Error(
			'flowsmith_invalid_datetime',
			sprintf(
				'%s must be a valid date/time, for example 2026-12-19 09:30:00.',
				$param_name
			),
			array( 'status' => 400 )
		);
	}
	return $dt->format( 'Y-m-d H:i:s' );
}

/**
 * List submissions for one Forminator form.
 *
 * @param WP_REST_Request $request Request object.
 * @return WP_REST_Response|WP_Error
 */
function flowsmith_forminator_list_submissions( WP_REST_Request $request ) {
	$plugin = flowsmith_forminator_requested_plugin( $request );
	if ( is_wp_error( $plugin ) ) {
		return $plugin;
	}
	if ( ! class_exists( 'Forminator_API' ) || ! class_exists( 'Forminator_Form_Entry_Model' ) ) {
		return new WP_Error(
			'flowsmith_forminator_unavailable',
			'Forminator is not active on this WordPress site.',
			array( 'status' => 503 )
		);
	}

	$form_id = absint( $request->get_param( 'form_id' ) );
	if ( ! $form_id ) {
		return new WP_Error(
			'flowsmith_invalid_form_id',
			'form_id is required.',
			array( 'status' => 400 )
		);
	}

	$args = array(
		'form_id'  => $form_id,
		'order_by' => 'entries.entry_id',
		'order'    => 'DESC',
	);

	$status = strtolower( trim( (string) $request->get_param( 'status' ) ) );
	if ( '' === $status ) {
		$status = 'active';
	}
	if ( 'all' !== $status ) {
		$args['status'] = sanitize_key( $status );
	}

	$submitted_after = sanitize_text_field( (string) $request->get_param( 'submitted_after' ) );
	$after           = sanitize_text_field( (string) $request->get_param( 'after' ) );
	$before          = sanitize_text_field( (string) $request->get_param( 'before' ) );

	if ( '' !== $submitted_after ) {
		$normalized_submitted_after = flowsmith_forminator_normalize_datetime( $submitted_after, 'submitted_after' );
		if ( is_wp_error( $normalized_submitted_after ) ) {
			return $normalized_submitted_after;
		}
		$after = $normalized_submitted_after;
	} elseif ( '' !== $after ) {
		$normalized_after = flowsmith_forminator_normalize_datetime( $after, 'after' );
		if ( is_wp_error( $normalized_after ) ) {
			return $normalized_after;
		}
		$after = $normalized_after;
	}

	$before_date = '';
	if ( '' !== $before ) {
		$normalized_before = flowsmith_forminator_normalize_datetime( $before, 'before' );
		if ( is_wp_error( $normalized_before ) ) {
			return $normalized_before;
		}
		$before_date = substr( $normalized_before, 0, 10 );
	}

	if ( '' !== $after || '' !== $before_date ) {
		$args['date_created'] = array(
			'' !== $after ? $after : '1970-01-01 00:00:00',
			'' !== $before_date ? $before_date : current_time( 'Y-m-d' ),
		);
	}

	$page     = max( 1, absint( $request->get_param( 'page' ) ) );
	$per_page = absint( $request->get_param( 'per_page' ) );
	$entries  = array();

	if ( $per_page > 0 ) {
		$per_page            = min( 500, max( 1, $per_page ) );
		$args['per_page']    = $per_page;
		$args['offset']      = ( $page - 1 ) * $per_page;
		$entries             = Forminator_Form_Entry_Model::query_entries( $args );
	} else {
		// No pagination supplied: return every matching submission.
		$batch_size = 100;
		$offset     = 0;
		$guard      = 0;
		do {
			$args['per_page'] = $batch_size;
			$args['offset']   = $offset;
			$batch            = Forminator_Form_Entry_Model::query_entries( $args );
			if ( ! is_array( $batch ) || empty( $batch ) ) {
				break;
			}
			foreach ( $batch as $entry ) {
				$entries[] = $entry;
			}
			$offset += $batch_size;
			++$guard;
		} while ( count( $batch ) === $batch_size && $guard < 100 );
	}

	if ( is_wp_error( $entries ) ) {
		return $entries;
	}

	$submissions = array();
	foreach ( (array) $entries as $entry ) {
		if ( ! ( $entry instanceof Forminator_Form_Entry_Model ) ) {
			continue;
		}

		$fields = array();
		foreach ( (array) $entry->meta_data as $meta_key => $meta ) {
			$meta_key = (string) $meta_key;
			if ( 0 === strpos( $meta_key, 'forminator_addon_' ) ) {
				continue;
			}
			$fields[ $meta_key ] = is_array( $meta ) && array_key_exists( 'value', $meta )
				? $meta['value']
				: $meta;
		}

		$submissions[] = array(
			'entry_id'     => (int) $entry->entry_id,
			'form_id'      => (int) $entry->form_id,
			'date_created' => isset( $entry->date_created_sql ) ? (string) $entry->date_created_sql : '',
			'status'       => isset( $entry->status )
				? (string) $entry->status
				: ( ! empty( $entry->is_spam ) ? 'spam' : 'active' ),
			'is_spam'      => ! empty( $entry->is_spam ),
			'fields'       => $fields,
		);
	}

	$total = Forminator_API::count_entries( $form_id );

	return rest_ensure_response(
		array(
			'form_plugin' => $plugin,
			'form_id'     => $form_id,
			'count'       => count( $submissions ),
			'total'       => is_wp_error( $total ) ? null : (int) $total,
			'submissions' => $submissions,
		)
	);
}

/**
 * Register the Flowsmith REST routes.
 */
add_action(
	'rest_api_init',
	function () {
		register_rest_route(
			'flowsmith/v1',
			'/forms',
			array(
				'methods'             => WP_REST_Server::READABLE,
				'callback'            => 'flowsmith_forminator_list_forms',
				'permission_callback' => 'flowsmith_forminator_can_read',
				'args'                => array(
					'form_plugin' => array(
						'required'          => false,
						'default'           => 'forminator',
						'sanitize_callback' => 'sanitize_key',
					),
				),
			)
		);

		register_rest_route(
			'flowsmith/v1',
			'/forms/(?P<form_id>\d+)/submissions',
			array(
				'methods'             => WP_REST_Server::READABLE,
				'callback'            => 'flowsmith_forminator_list_submissions',
				'permission_callback' => 'flowsmith_forminator_can_read',
				'args'                => array(
					'form_plugin' => array(
						'required'          => false,
						'default'           => 'forminator',
						'sanitize_callback' => 'sanitize_key',
					),
					'form_id'     => array(
						'required'          => true,
						'validate_callback' => function ( $value ) {
							return absint( $value ) > 0;
						},
					),
					'page'            => array(
						'required'          => false,
						'validate_callback' => function ( $value ) {
							return absint( $value ) > 0;
						},
					),
					'per_page'        => array(
						'required'          => false,
						'validate_callback' => function ( $value ) {
							return absint( $value ) > 0 && absint( $value ) <= 500;
						},
					),
					'submitted_after' => array(
						'required' => false,
					),
				),
			)
		);
	}
);
